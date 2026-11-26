"""Conservative, scope-aware SQL signals and deterministic sort-key votes."""

import math
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations

from benchbox._vendor import sqlglot
from benchbox._vendor.sqlglot import exp
from benchbox._vendor.sqlglot.optimizer.qualify import qualify
from benchbox._vendor.sqlglot.optimizer.scope import Scope, traverse_scope


ROLE_WEIGHTS = {
    "direct_filter": 4.0,
    "filtered_join": 3.0,
    "join_key": 1.0,
    "group_key": 0.5,
    "order_key": 0.5,
}


@dataclass(frozen=True)
class ColumnRef:
    table: str
    column: str
    instance: tuple


def unwrap(expression):
    while isinstance(expression, exp.Paren):
        expression = expression.this
    return expression


def constant(expression):
    expression = unwrap(expression)
    if isinstance(expression, (exp.Literal, exp.Null, exp.Boolean)):
        return True
    if isinstance(expression, (exp.Cast, exp.Neg, exp.Interval)):
        return constant(expression.this)
    if isinstance(expression, (exp.Add, exp.Sub, exp.Mul, exp.Div)):
        return constant(expression.this) and constant(expression.expression)
    return False


def and_terms(expression):
    expression = unwrap(expression)
    if isinstance(expression, exp.And):
        yield from and_terms(expression.this)
        yield from and_terms(expression.expression)
    else:
        yield expression


def filter_column(term):
    if isinstance(term, (exp.EQ, exp.GT, exp.GTE, exp.LT, exp.LTE)):
        left, right = unwrap(term.this), unwrap(term.expression)
        if isinstance(left, exp.Column) and constant(right):
            return left
        if isinstance(right, exp.Column) and constant(left):
            return right
    elif isinstance(term, exp.Between):
        if isinstance(unwrap(term.this), exp.Column) and constant(term.args["low"]) and constant(term.args["high"]):
            return unwrap(term.this)
    elif isinstance(term, exp.In):
        if isinstance(unwrap(term.this), exp.Column) and not term.args.get("query") and term.expressions and all(constant(value) for value in term.expressions):
            return unwrap(term.this)
    elif isinstance(term, exp.Is):
        if isinstance(unwrap(term.this), exp.Column) and isinstance(term.expression, exp.Null):
            return unwrap(term.this)
    return None


class QueryAnalyzer:
    def __init__(self, schema, target):
        self.schema = schema
        self.target = target
        self.diagnostics = set()
        self.signals = defaultdict(set)
        self.tables = set()
        self.scope_ids = {}

    def warn(self, code, detail):
        self.diagnostics.add((code, detail[:350]))

    def signal(self, reference, role, detail):
        if reference is not None and reference.table == self.target:
            self.signals[(reference.column, role)].add(detail[:350])

    def resolve(self, scope, column, path=(), seen=frozenset()):
        column = unwrap(column)
        if not isinstance(column, exp.Column):
            return None
        alias, name = column.table.lower(), column.name.lower()
        marker = (self.scope_ids[id(scope)], alias, name)
        if marker in seen:
            self.warn("unresolved_lineage", f"Cyclic output alias: {column.sql()}")
            return None
        seen = seen | {marker}
        sources = {key.lower(): value[1] for key, value in scope.selected_sources.items()}
        if not alias:
            return self.resolve_projection(scope, name, path, seen)
        if alias not in sources:
            self.warn("unresolved_lineage", f"Outer or unknown alias is not inferred: {column.sql()}")
            return None
        source = sources[alias]
        instance = path + ((self.scope_ids[id(scope)], alias),)
        if isinstance(source, exp.Table):
            table = source.name.lower()
            if source.db and source.db.lower() != "main":
                self.warn("unsupported_schema", source.sql())
                return None
            if source.catalog:
                self.warn("unsupported_catalog", source.sql())
                return None
            if table in self.schema and name in self.schema[table]:
                return ColumnRef(table, name, instance)
            self.warn("unresolved_lineage", f"Column not present in catalog: {table}.{name}")
        elif isinstance(source, Scope):
            return self.resolve_projection(source, name, instance, seen)
        else:
            self.warn("unsupported_source", column.sql())
        return None

    def resolve_projection(self, source, name, path, seen):
        if not isinstance(source.expression, exp.Select):
            self.warn("unsupported_lineage", f"Cannot trace {name} through {type(source.expression).__name__}")
            return None
        matches = [projection for projection in source.expression.selects if projection.alias_or_name.lower() == name]
        if len(matches) != 1:
            self.warn("unresolved_lineage", f"No unique projection for {name}")
            return None
        projection = matches[0]
        value = unwrap(projection.this if isinstance(projection, exp.Alias) else projection)
        if isinstance(value, exp.Column):
            return self.resolve(source, value, path, seen)
        self.warn("unsupported_lineage", f"Computed/aggregate output is not a pass-through: {projection.sql()}")
        return None

    def analyze(self, query_id, sql):
        try:
            statements = sqlglot.parse(sql, read="duckdb")
            if len(statements) != 1 or not isinstance(statements[0], (exp.Select, exp.SetOperation)):
                raise ValueError("Expected exactly one SELECT workload statement")
            tree = qualify(
                statements[0], dialect="duckdb", schema=self.schema,
                identify=False, validate_qualify_columns=True, expand_stars=True,
            )
            scopes = list(traverse_scope(tree))
            self.scope_ids = {id(scope): index for index, scope in enumerate(scopes)}
            active = set()

            def visit(scope):
                if id(scope) in active:
                    return
                active.add(id(scope))
                for _, source in scope.selected_sources.values():
                    if isinstance(source, Scope):
                        visit(source)
                for child in [*scope.subquery_scopes, *scope.set_operation_scopes]:
                    visit(child)

            visit(scopes[-1])
            for scope in scopes:
                if id(scope) not in active:
                    continue
                for _, source in scope.selected_sources.values():
                    if isinstance(source, exp.Table) and source.name.lower() in self.schema:
                        if not source.catalog and (not source.db or source.db.lower() == "main"):
                            self.tables.add(source.name.lower())
                if isinstance(scope.expression, exp.Select):
                    self.analyze_select(scope)
                else:
                    self.warn("set_operation_limit", f"Child SELECTs analyzed; outer {type(scope.expression).__name__} lineage is not inferred")
        except (sqlglot.errors.SqlglotError, ValueError) as error:
            return {
                "query_id": query_id, "status": "unresolved", "tables": [], "signals": [],
                "diagnostics": [{"code": "qualification_or_parse_error", "detail": f"{type(error).__name__}: {error}"[:500]}],
            }
        return {
            "query_id": query_id,
            "status": "analyzed_with_limits" if self.diagnostics else "analyzed",
            "tables": sorted(self.tables),
            "signals": [
                {"column": column, "role": role, "examples": sorted(examples)}
                for (column, role), examples in sorted(self.signals.items())
            ],
            "diagnostics": [{"code": code, "detail": detail} for code, detail in sorted(self.diagnostics)],
        }

    def analyze_select(self, scope):
        select = scope.expression
        if select.args.get("having") is not None:
            self.warn("post_aggregate_filter_ignored", "HAVING is not treated as a base-table filter")
        joins = select.args.get("joins", [])
        safe_joins = all(
            not join.args.get("side")
            and (join.args.get("kind") or "").upper() in {"", "INNER", "CROSS"}
            and not join.args.get("method")
            for join in joins
        )
        if not safe_joins:
            self.warn("unsupported_join_scope", "Outer/semi/anti/natural join scope: join and ON-filter inference disabled")
        predicates = []
        where = select.args.get("where")
        if where is not None:
            predicates.extend(and_terms(where.this))
        if safe_joins:
            for join in joins:
                if join.args.get("on") is not None:
                    predicates.extend(and_terms(join.args["on"]))
                if join.args.get("using"):
                    self.warn("unsupported_using", "JOIN USING is not used as an inferred equality edge")
        filters = []
        edges = []
        for term in predicates:
            if safe_joins and isinstance(term, exp.EQ) and isinstance(unwrap(term.this), exp.Column) and isinstance(unwrap(term.expression), exp.Column):
                left = self.resolve(scope, unwrap(term.this))
                right = self.resolve(scope, unwrap(term.expression))
                if left is not None and right is not None:
                    edges.append((left, right, term.sql()))
                    self.signal(left, "join_key", term.sql())
                    self.signal(right, "join_key", term.sql())
                continue
            column = filter_column(term)
            if column is not None:
                reference = self.resolve(scope, column)
                if reference is not None:
                    filters.append((reference, term.sql()))
                    self.signal(reference, "direct_filter", term.sql())
            else:
                code = "unsupported_disjunction" if isinstance(term, exp.Or) else "unsupported_predicate"
                self.warn(code, term.sql())
        for left, right, equality in edges:
            for target, neighbor in ((left, right), (right, left)):
                if target.table != self.target or neighbor.table == self.target:
                    continue
                for filtered, predicate in filters:
                    if neighbor.instance == filtered.instance:
                        self.signal(target, "filtered_join", f"{equality}; filter on {filtered.table}.{filtered.column}: {predicate}")
        for clause, role in (("group", "group_key"), ("order", "order_key")):
            node = select.args.get(clause)
            if node is not None:
                for value in node.expressions:
                    value = unwrap(value.this if isinstance(value, exp.Ordered) else value)
                    if isinstance(value, exp.Column):
                        self.signal(self.resolve(scope, value), role, f"{clause.upper()} BY {value.sql()}")
                    else:
                        self.warn(f"unsupported_{clause}_expression", value.sql())


def vote_workload(workload, schema, target, weights=None, top_columns=3, max_pairs=2):
    schema = {table.lower(): {column.lower(): dtype for column, dtype in columns.items()} for table, columns in schema.items()}
    target = target.lower()
    if target not in schema:
        raise ValueError(f"Target table not found in main schema: {target}")
    if not 1 <= top_columns <= 10 or not 0 <= max_pairs <= 10:
        raise ValueError("Use 1–10 top columns and 0–10 ordered pairs")
    ids = [query["id"] for query in workload]
    if not ids or len(set(ids)) != len(ids):
        raise ValueError("Workload must contain unique query-part IDs")
    supplied = {} if weights is None else weights
    if not isinstance(supplied, dict) or set(supplied) - set(ids):
        raise ValueError("Weights must map known frozen query-part IDs to numbers")
    effective = {query_id: supplied.get(query_id, 1.0) for query_id in ids}
    if any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0 for value in effective.values()):
        raise ValueError("Query weights must be finite nonnegative numbers")
    if not any(effective.values()):
        raise ValueError("At least one query part must have positive weight")
    analyses = []
    column_evidence = defaultdict(list)
    usage = defaultdict(list)
    for query in workload:
        query_id = query["id"]
        weight = effective[query_id]
        if weight == 0:
            analyses.append({"query_id": query_id, "status": "excluded_zero_weight", "tables": [], "signals": [], "diagnostics": []})
            continue
        analysis = QueryAnalyzer(schema, target).analyze(query_id, query["sql"])
        analyses.append(analysis)
        for table in analysis["tables"]:
            usage[table].append(query_id)
        grouped = defaultdict(list)
        for signal in analysis["signals"]:
            grouped[signal["column"]].append(signal)
        for column, signals in grouped.items():
            strongest = min(signals, key=lambda signal: (-ROLE_WEIGHTS[signal["role"]], signal["role"]))
            contribution = weight * ROLE_WEIGHTS[strongest["role"]]
            if not math.isfinite(contribution):
                raise ValueError("Query weights are too large to score safely")
            column_evidence[column].append({
                "query_id": query_id, "query_weight": weight,
                "strongest_role": strongest["role"], "contribution": contribution,
                "signals": signals,
            })
    columns = []
    for column, evidence in column_evidence.items():
        score = sum(item["contribution"] for item in evidence)
        if not math.isfinite(score):
            raise ValueError("Accumulated query weights are too large")
        columns.append({
            "column": column, "vote_score": score, "query_ids": [item["query_id"] for item in evidence],
            "query_part_count": len(evidence), "evidence": evidence,
            "role_query_counts": {role: sum(any(signal["role"] == role for signal in item["signals"]) for item in evidence) for role in ROLE_WEIGHTS},
        })
    columns.sort(key=lambda item: (-item["vote_score"], item["column"]))
    for rank, column in enumerate(columns, 1):
        column["rank"] = rank
    top = columns[:top_columns]
    candidates = [{"kind": "original", "order_by": [], "vote_score": 0.0, "reason": "Unchanged layout is always retained as the control"}]
    for column in top:
        candidates.append({"kind": "single", "order_by": [column["column"]], "vote_score": column["vote_score"], "query_ids": column["query_ids"], "reason": "Ranked by strongest signal per query part; not a measured improvement"})
    pairs = []
    for left, right in combinations(top, 2):
        shared = sorted(set(left["query_ids"]) & set(right["query_ids"]))
        if shared:
            pairs.append((sum(effective[query_id] for query_id in shared), left["vote_score"] + right["vote_score"], left, right, shared))
    pairs.sort(key=lambda pair: (-pair[0], -pair[1], pair[2]["column"], pair[3]["column"]))
    ordered_pairs = 0
    for shared_weight, _, left, right, shared in pairs:
        for primary, secondary in ((left, right), (right, left)):
            if ordered_pairs >= max_pairs:
                break
            candidates.append({
                "kind": "ordered_pair", "order_by": [primary["column"], secondary["column"]],
                "vote_score": primary["vote_score"] + 0.25 * secondary["vote_score"],
                "cooccurrence_weight": shared_weight, "query_ids": shared,
                "reason": "Co-occurring keys; both prefix orders considered subject to pair budget",
            })
            ordered_pairs += 1
    return {
        "schema_version": 1, "phase": "candidate_vote", "target_table": target,
        "measured_layouts": False, "recommended_layout": None,
        "scoring": {"role_weights": ROLE_WEIGHTS, "query_weights": effective, "rule": "Sum query_weight × strongest applicable role per column per frozen query part", "ordered_pair_score": "Primary column score + 0.25 × secondary score; proposal heuristic only", "pair_selection": "Positive co-occurrence, then combined score, then lexical ties; both orders while budget permits"},
        "limits": {"top_columns": top_columns, "max_ordered_pairs": max_pairs},
        "table_usage": sorted([{"table": table, "query_ids": query_ids, "query_part_count": len(query_ids), "weighted_query_presence": sum(effective[query_id] for query_id in query_ids)} for table, query_ids in usage.items()], key=lambda item: (-item["weighted_query_presence"], item["table"])),
        "column_votes": columns, "layout_candidates": candidates, "query_analysis": analyses,
        "limitations": [
            "Votes shortlist experiments; no speedup, selectivity or optimality is estimated.",
            "Same-scope inner equijoin propagation only; filters inside derived relations are not pushed across scope boundaries.",
            "Simple pass-through projections are resolved; aggregate/computed/set-operation output lineage is not inferred.",
            "OR/NOT, function-wrapped predicates, subquery filters and outer/semi/anti/natural-join inference are conservatively skipped.",
            "Grouping/ordering are weak signals only; top-two keys need not be the best compound physical order.",
            "Each frozen SQL part is one workload occurrence by default; warmups, trials and retries do not add votes.",
        ],
    }
