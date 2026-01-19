# qpooler.sql.spatial - PostGIS spatial query helpers
from typing import Optional, List, Tuple


class SpatialHelper:
    """
    PostGIS spatial query helpers.
    All methods return (sql, params) tuples.

    SRID is ALWAYS explicit - no implicit transformations.
    """

    @staticmethod
    def st_intersects(
        table: str,
        geom_column: str,
        wkt: str,
        srid: int,
        columns: List[str] = None,
    ) -> Tuple[str, Tuple]:
        """
        Find features intersecting geometry.

        Args:
            table: Table name
            geom_column: Geometry column name
            wkt: WKT geometry
            srid: SRID (required, explicit)
            columns: Columns to select (default *)

        Returns:
            (sql, params) tuple
        """
        cols = ", ".join(columns) if columns else "*"
        sql = f"""
SELECT {cols}
FROM {table}
WHERE ST_Intersects({geom_column}, ST_SetSRID(ST_GeomFromText(%s), %s))
"""
        return sql.strip(), (wkt, srid)

    @staticmethod
    def st_within_distance(
        table: str,
        geom_column: str,
        wkt: str,
        srid: int,
        distance: float,
        columns: List[str] = None,
    ) -> Tuple[str, Tuple]:
        """
        Find features within distance of geometry.

        Args:
            table: Table name
            geom_column: Geometry column
            wkt: WKT geometry
            srid: SRID
            distance: Distance in CRS units
            columns: Columns to select

        Returns:
            (sql, params) tuple
        """
        cols = ", ".join(columns) if columns else "*"
        sql = f"""
SELECT {cols}
FROM {table}
WHERE ST_DWithin(
    {geom_column},
    ST_SetSRID(ST_GeomFromText(%s), %s),
    %s
)
"""
        return sql.strip(), (wkt, srid, distance)

    @staticmethod
    def st_bbox(
        table: str,
        geom_column: str,
        xmin: float,
        ymin: float,
        xmax: float,
        ymax: float,
        srid: int,
        columns: List[str] = None,
    ) -> Tuple[str, Tuple]:
        """
        Find features within bounding box.
        Uses && operator for index efficiency.

        Args:
            table: Table name
            geom_column: Geometry column
            xmin, ymin, xmax, ymax: Bbox coordinates
            srid: SRID
            columns: Columns to select

        Returns:
            (sql, params) tuple
        """
        cols = ", ".join(columns) if columns else "*"
        sql = f"""
SELECT {cols}
FROM {table}
WHERE {geom_column} && ST_MakeEnvelope(%s, %s, %s, %s, %s)
"""
        return sql.strip(), (xmin, ymin, xmax, ymax, srid)

    @staticmethod
    def st_transform(
        table: str,
        geom_column: str,
        target_srid: int,
        columns: List[str] = None,
        where: Optional[str] = None,
        where_params: Optional[Tuple] = None,
    ) -> Tuple[str, Tuple]:
        """
        Select with geometry transformation.

        Args:
            table: Table name
            geom_column: Geometry column
            target_srid: Target SRID
            columns: Other columns to select
            where: WHERE clause
            where_params: WHERE parameters

        Returns:
            (sql, params) tuple
        """
        other_cols = ", ".join(columns) + ", " if columns else ""
        sql = f"""
SELECT {other_cols}ST_Transform({geom_column}, %s) AS geom
FROM {table}
"""
        params = [target_srid]

        if where:
            sql += f" WHERE {where}"
            if where_params:
                params.extend(where_params)

        return sql.strip(), tuple(params)

    @staticmethod
    def st_centroid(
        table: str,
        geom_column: str,
        columns: List[str] = None,
        where: Optional[str] = None,
        where_params: Optional[Tuple] = None,
    ) -> Tuple[str, Tuple]:
        """
        Select with centroid calculation.

        Returns:
            (sql, params) tuple
        """
        other_cols = ", ".join(columns) + ", " if columns else ""
        sql = f"""
SELECT {other_cols}ST_Centroid({geom_column}) AS centroid
FROM {table}
"""
        if where:
            sql += f" WHERE {where}"
            return sql.strip(), where_params or ()

        return sql.strip(), ()

    @staticmethod
    def st_buffer(
        table: str,
        geom_column: str,
        distance: float,
        columns: List[str] = None,
        where: Optional[str] = None,
        where_params: Optional[Tuple] = None,
    ) -> Tuple[str, Tuple]:
        """
        Select with buffer calculation.

        Returns:
            (sql, params) tuple
        """
        other_cols = ", ".join(columns) + ", " if columns else ""
        sql = f"""
SELECT {other_cols}ST_Buffer({geom_column}, %s) AS buffered
FROM {table}
"""
        params = [distance]

        if where:
            sql += f" WHERE {where}"
            if where_params:
                params.extend(where_params)

        return sql.strip(), tuple(params)

    @staticmethod
    def st_area(
        table: str,
        geom_column: str,
        id_column: str = "id",
        where: Optional[str] = None,
        where_params: Optional[Tuple] = None,
    ) -> Tuple[str, Tuple]:
        """
        Calculate area for geometries.

        Returns:
            (sql, params) tuple
        """
        sql = f"""
SELECT {id_column}, ST_Area({geom_column}) AS area
FROM {table}
"""
        if where:
            sql += f" WHERE {where}"
            return sql.strip(), where_params or ()

        return sql.strip(), ()

    @staticmethod
    def st_nearest(
        table: str,
        geom_column: str,
        wkt: str,
        srid: int,
        limit: int = 1,
        columns: List[str] = None,
    ) -> Tuple[str, Tuple]:
        """
        Find nearest features using KNN.
        Uses <-> operator for index efficiency.

        Args:
            table: Table name
            geom_column: Geometry column
            wkt: Reference geometry WKT
            srid: SRID
            limit: Number of results
            columns: Columns to select

        Returns:
            (sql, params) tuple
        """
        cols = ", ".join(columns) if columns else "*"
        sql = f"""
SELECT {cols},
       ST_Distance({geom_column}, ST_SetSRID(ST_GeomFromText(%s), %s)) AS distance
FROM {table}
ORDER BY {geom_column} <-> ST_SetSRID(ST_GeomFromText(%s), %s)
LIMIT %s
"""
        return sql.strip(), (wkt, srid, wkt, srid, limit)

    @staticmethod
    def check_srid(table: str, geom_column: str) -> Tuple[str, Tuple]:
        """
        Check SRID of geometry column.

        Returns:
            (sql, params) tuple
        """
        sql = f"""
SELECT DISTINCT ST_SRID({geom_column}) AS srid
FROM {table}
WHERE {geom_column} IS NOT NULL
LIMIT 1
"""
        return sql.strip(), ()
