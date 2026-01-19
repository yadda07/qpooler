# qpooler.sql.builder - Fluent query builder
from typing import Optional, List, Tuple, Any


class QueryBuilder:
    """
    Fluent SQL query builder for safe query construction.
    Prevents SQL injection by using parameterized queries.

    Example:
        sql, params = (QueryBuilder()
            .select("id", "name", "geom")
            .from_table("parcelles")
            .where("surface > %s", (1000,))
            .order_by("surface DESC")
            .limit(100)
            .build())
    """

    def __init__(self):
        self._select_cols: List[str] = []
        self._from: Optional[str] = None
        self._joins: List[str] = []
        self._where_clauses: List[str] = []
        self._where_params: List[Any] = []
        self._group_by: Optional[str] = None
        self._having: Optional[str] = None
        self._having_params: List[Any] = []
        self._order_by: Optional[str] = None
        self._limit: Optional[int] = None
        self._offset: Optional[int] = None

    def select(self, *columns: str) -> "QueryBuilder":
        """Add SELECT columns."""
        self._select_cols.extend(columns)
        return self

    def select_distinct(self, *columns: str) -> "QueryBuilder":
        """Add SELECT DISTINCT columns."""
        if self._select_cols:
            self._select_cols[0] = f"DISTINCT {columns[0]}"
            self._select_cols.extend(columns[1:])
        else:
            self._select_cols.append(f"DISTINCT {columns[0]}")
            self._select_cols.extend(columns[1:])
        return self

    def from_table(self, table: str, alias: Optional[str] = None) -> "QueryBuilder":
        """Set FROM table."""
        self._from = f"{table} {alias}" if alias else table
        return self

    def join(
        self,
        table: str,
        on: str,
        join_type: str = "INNER",
    ) -> "QueryBuilder":
        """Add JOIN clause."""
        self._joins.append(f"{join_type} JOIN {table} ON {on}")
        return self

    def left_join(self, table: str, on: str) -> "QueryBuilder":
        """Add LEFT JOIN."""
        return self.join(table, on, "LEFT")

    def where(self, clause: str, params: Tuple = ()) -> "QueryBuilder":
        """Add WHERE clause with AND."""
        self._where_clauses.append(clause)
        self._where_params.extend(params)
        return self

    def where_in(self, column: str, values: List[Any]) -> "QueryBuilder":
        """Add WHERE column IN (...) clause."""
        placeholders = ", ".join(["%s"] * len(values))
        self._where_clauses.append(f"{column} IN ({placeholders})")
        self._where_params.extend(values)
        return self

    def where_not_null(self, column: str) -> "QueryBuilder":
        """Add WHERE column IS NOT NULL."""
        self._where_clauses.append(f"{column} IS NOT NULL")
        return self

    def where_null(self, column: str) -> "QueryBuilder":
        """Add WHERE column IS NULL."""
        self._where_clauses.append(f"{column} IS NULL")
        return self

    def group_by(self, *columns: str) -> "QueryBuilder":
        """Set GROUP BY clause."""
        self._group_by = ", ".join(columns)
        return self

    def having(self, clause: str, params: Tuple = ()) -> "QueryBuilder":
        """Set HAVING clause."""
        self._having = clause
        self._having_params.extend(params)
        return self

    def order_by(self, clause: str) -> "QueryBuilder":
        """Set ORDER BY clause."""
        self._order_by = clause
        return self

    def limit(self, n: int) -> "QueryBuilder":
        """Set LIMIT."""
        self._limit = int(n)
        return self

    def offset(self, n: int) -> "QueryBuilder":
        """Set OFFSET."""
        self._offset = int(n)
        return self

    def build(self) -> Tuple[str, Tuple]:
        """
        Build final SQL query and params.

        Returns:
            (sql, params) tuple
        """
        if not self._from:
            raise ValueError("FROM table is required")

        parts = []

        # SELECT
        cols = ", ".join(self._select_cols) if self._select_cols else "*"
        parts.append(f"SELECT {cols}")

        # FROM
        parts.append(f"FROM {self._from}")

        # JOINs
        for join in self._joins:
            parts.append(join)

        # WHERE
        if self._where_clauses:
            parts.append("WHERE " + " AND ".join(self._where_clauses))

        # GROUP BY
        if self._group_by:
            parts.append(f"GROUP BY {self._group_by}")

        # HAVING
        if self._having:
            parts.append(f"HAVING {self._having}")

        # ORDER BY
        if self._order_by:
            parts.append(f"ORDER BY {self._order_by}")

        # LIMIT
        if self._limit is not None:
            parts.append(f"LIMIT {self._limit}")

        # OFFSET
        if self._offset is not None:
            parts.append(f"OFFSET {self._offset}")

        sql = "\n".join(parts)
        params = tuple(self._where_params + self._having_params)

        return sql, params

    def build_count(self) -> Tuple[str, Tuple]:
        """
        Build COUNT query (ignores SELECT columns, ORDER, LIMIT, OFFSET).

        Returns:
            (sql, params) tuple
        """
        if not self._from:
            raise ValueError("FROM table is required")

        parts = ["SELECT COUNT(*)"]
        parts.append(f"FROM {self._from}")

        for join in self._joins:
            parts.append(join)

        if self._where_clauses:
            parts.append("WHERE " + " AND ".join(self._where_clauses))

        if self._group_by:
            parts.append(f"GROUP BY {self._group_by}")

        if self._having:
            parts.append(f"HAVING {self._having}")

        sql = "\n".join(parts)
        params = tuple(self._where_params + self._having_params)

        return sql, params

    def clone(self) -> "QueryBuilder":
        """Create a copy of this builder."""
        new = QueryBuilder()
        new._select_cols = list(self._select_cols)
        new._from = self._from
        new._joins = list(self._joins)
        new._where_clauses = list(self._where_clauses)
        new._where_params = list(self._where_params)
        new._group_by = self._group_by
        new._having = self._having
        new._having_params = list(self._having_params)
        new._order_by = self._order_by
        new._limit = self._limit
        new._offset = self._offset
        return new
