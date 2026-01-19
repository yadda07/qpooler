# qpooler.sql.helpers - SQL utility functions
from typing import Optional, List, Tuple, Any


class SQLHelper:
    """
    SQL helper utilities for common PostgreSQL operations.
    All methods return (sql, params) tuples for safe execution.
    """

    @staticmethod
    def select(
        table: str,
        columns: List[str] = None,
        where: Optional[str] = None,
        params: Optional[Tuple] = None,
        order_by: Optional[str] = None,
        limit: Optional[int] = None,
        offset: Optional[int] = None,
    ) -> Tuple[str, Tuple]:
        """
        Build SELECT query.

        Args:
            table: Table name
            columns: Column list (default *)
            where: WHERE clause (without WHERE keyword)
            params: Parameters for WHERE clause
            order_by: ORDER BY clause
            limit: LIMIT value
            offset: OFFSET value

        Returns:
            (sql, params) tuple
        """
        cols = ", ".join(columns) if columns else "*"
        sql = f"SELECT {cols} FROM {table}"

        if where:
            sql += f" WHERE {where}"

        if order_by:
            sql += f" ORDER BY {order_by}"

        if limit is not None:
            sql += f" LIMIT {int(limit)}"

        if offset is not None:
            sql += f" OFFSET {int(offset)}"

        return sql, params or ()

    @staticmethod
    def insert(
        table: str,
        columns: List[str],
        values: Tuple,
        returning: Optional[str] = None,
    ) -> Tuple[str, Tuple]:
        """
        Build INSERT query.

        Args:
            table: Table name
            columns: Column names
            values: Values tuple
            returning: RETURNING clause (e.g., 'id')

        Returns:
            (sql, params) tuple
        """
        cols = ", ".join(columns)
        placeholders = ", ".join(["%s"] * len(values))
        sql = f"INSERT INTO {table} ({cols}) VALUES ({placeholders})"

        if returning:
            sql += f" RETURNING {returning}"

        return sql, values

    @staticmethod
    def update(
        table: str,
        set_columns: List[str],
        set_values: Tuple,
        where: str,
        where_params: Tuple,
    ) -> Tuple[str, Tuple]:
        """
        Build UPDATE query.

        Args:
            table: Table name
            set_columns: Columns to update
            set_values: New values
            where: WHERE clause
            where_params: WHERE parameters

        Returns:
            (sql, params) tuple
        """
        set_clause = ", ".join([f"{col} = %s" for col in set_columns])
        sql = f"UPDATE {table} SET {set_clause} WHERE {where}"
        return sql, set_values + where_params

    @staticmethod
    def delete(
        table: str,
        where: str,
        params: Tuple,
    ) -> Tuple[str, Tuple]:
        """
        Build DELETE query.

        Args:
            table: Table name
            where: WHERE clause
            params: WHERE parameters

        Returns:
            (sql, params) tuple
        """
        sql = f"DELETE FROM {table} WHERE {where}"
        return sql, params

    @staticmethod
    def count(
        table: str,
        where: Optional[str] = None,
        params: Optional[Tuple] = None,
    ) -> Tuple[str, Tuple]:
        """
        Build COUNT query.

        Returns:
            (sql, params) tuple
        """
        sql = f"SELECT COUNT(*) FROM {table}"
        if where:
            sql += f" WHERE {where}"
        return sql, params or ()

    @staticmethod
    def exists(
        table: str,
        where: str,
        params: Tuple,
    ) -> Tuple[str, Tuple]:
        """
        Build EXISTS query.

        Returns:
            (sql, params) tuple
        """
        sql = f"SELECT EXISTS(SELECT 1 FROM {table} WHERE {where})"
        return sql, params

    @staticmethod
    def upsert(
        table: str,
        columns: List[str],
        values: Tuple,
        conflict_columns: List[str],
        update_columns: Optional[List[str]] = None,
    ) -> Tuple[str, Tuple]:
        """
        Build INSERT ... ON CONFLICT (upsert) query.

        Args:
            table: Table name
            columns: All columns
            values: Values
            conflict_columns: Columns for ON CONFLICT
            update_columns: Columns to update on conflict (default: all except conflict)

        Returns:
            (sql, params) tuple
        """
        cols = ", ".join(columns)
        placeholders = ", ".join(["%s"] * len(values))
        conflict = ", ".join(conflict_columns)

        if update_columns is None:
            update_columns = [c for c in columns if c not in conflict_columns]

        update_clause = ", ".join([f"{col} = EXCLUDED.{col}" for col in update_columns])

        sql = f"""INSERT INTO {table} ({cols}) VALUES ({placeholders})
ON CONFLICT ({conflict}) DO UPDATE SET {update_clause}"""

        return sql, values

    @staticmethod
    def batch_insert(
        table: str,
        columns: List[str],
        rows: List[Tuple],
    ) -> Tuple[str, Tuple]:
        """
        Build batch INSERT query for multiple rows.

        Args:
            table: Table name
            columns: Column names
            rows: List of value tuples

        Returns:
            (sql, params) tuple with flattened params
        """
        cols = ", ".join(columns)
        row_placeholder = "(" + ", ".join(["%s"] * len(columns)) + ")"
        values_clause = ", ".join([row_placeholder] * len(rows))

        sql = f"INSERT INTO {table} ({cols}) VALUES {values_clause}"

        # Flatten params
        params = tuple(val for row in rows for val in row)
        return sql, params
