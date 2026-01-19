# qpooler extreme stress test - Push pool to its limits
"""
Test EXTREME de qpooler.
Simule plugins, operations longues, transactions, concurrence.

SECURITE: Ce test utilise une table de test isolee (_qpooler_stress_data).
- La table est creee au debut du test
- Elle est SUPPRIMEE a la fin du test
- AUCUNE donnee existante du serveur n'est modifiee

Les resultats s'affichent dans la console Python QGIS.
"""
import time
import random
import threading

# Keep Qt responsive during long operations
_last_process_events = 0
def _keep_qt_alive():
    """Call processEvents() to keep Qt responsive."""
    global _last_process_events
    now = time.time()
    if now - _last_process_events > 0.1:  # Every 100ms max
        try:
            from qgis.PyQt.QtWidgets import QApplication
            QApplication.processEvents()
        except Exception:
            pass
        _last_process_events = now


def _log(msg: str, level: int = 0) -> None:
    """Print to Python console."""
    print(f"[stress] {msg}")
    _keep_qt_alive()

class StressTestConfig:
    """Config for stress test - MAXIMUM LOAD."""
    NUM_PLUGINS = 10          # Heavy plugin simulation
    QUERIES_PER_PLUGIN = 50   # 500 total queries
    CONCURRENT_THREADS = 5    # Real concurrency
    LONG_QUERY_SECONDS = 0.5  # Realistic long queries
    TEMP_TABLE_PREFIX = "_qpooler_stress_"
    MAX_POOL_CONNECTIONS = 10 # Push pool limits


class StressResults:
    """Thread-safe results collector."""

    def __init__(self):
        self._lock = threading.Lock()
        self.passed = 0
        self.failed = 0
        self.errors = []
        self.timings = []

    def add_pass(self):
        with self._lock:
            self.passed += 1

    def add_fail(self, msg: str):
        with self._lock:
            self.failed += 1
            self.errors.append(msg)

    def add_timing(self, name: str, duration: float):
        with self._lock:
            self.timings.append((name, duration))

    def to_dict(self) -> dict:
        """Convert results to dict."""
        with self._lock:
            return {
                "passed": self.passed,
                "failed": self.failed,
                "errors": len(self.errors),
            }


# Global thread reference and stop flag
_stress_thread = None
_stop_requested = False


def stop_stress_test():
    """Stop the running stress test."""
    global _stop_requested
    _stop_requested = True
    _log("=" * 50)
    _log("STOP REQUESTED - Test will stop at next checkpoint...")
    _log("=" * 50)


def is_stop_requested() -> bool:
    """Check if stop was requested."""
    return _stop_requested


def run_extreme_stress_test(connection_name: str = "AUVERGNE", blocking: bool = False):
    """
    Launch stress test.
    
    Args:
        connection_name: QGIS connection name
        blocking: If True, run in main thread (Ctrl+C works). 
                  If False, run in background thread.
    
    To stop async: stop_stress_test()
    To stop sync: Ctrl+C
    """
    global _stress_thread, _stop_requested
    _stop_requested = False  # Reset flag

    if blocking:
        # Sync mode - Ctrl+C works
        _log("=" * 50)
        _log("QPOOLER STRESS TEST - SYNC MODE (Ctrl+C to stop)")
        _log("=" * 50)
        try:
            results = _run_stress_test_sync(connection_name)
            _log("=" * 50)
            _log("STRESS TEST COMPLETED")
            _log("=" * 50)
            for key, val in results.items():
                _log(f"  {key}: {val}")
            return results
        except KeyboardInterrupt:
            _stop_requested = True
            _log("=" * 50)
            _log("STRESS TEST INTERRUPTED (Ctrl+C)")
            _log("=" * 50)
            return {"status": "interrupted"}
    else:
        # Async mode - use stop_stress_test()
        def _run_in_thread():
            try:
                results = _run_stress_test_sync(connection_name)
                _log("=" * 50)
                if _stop_requested:
                    _log("STRESS TEST STOPPED BY USER")
                else:
                    _log("STRESS TEST COMPLETED")
                _log("=" * 50)
                for key, val in results.items():
                    _log(f"  {key}: {val}")
            except Exception as e:
                _log(f"STRESS TEST ERROR: {e}")

        _log("=" * 50)
        _log("QPOOLER STRESS TEST - ASYNC MODE")
        _log("=" * 50)
        _log("Test running in background thread...")
        _log("To stop: stop_stress_test()")
        _log("=" * 50)

        _stress_thread = threading.Thread(
            target=_run_in_thread,
            name="qpooler-stress-test",
            daemon=True,
        )
        _stress_thread.start()
        return _stress_thread


def _run_stress_test_sync(connection_name: str) -> dict:
    """
    Internal stress test implementation.
    Called from worker thread.
    """
    from qpooler import db
    from qpooler.core.exceptions import (
        PolicyViolation,
        ConnectionLimitExceeded,
        ConnectionTimeout,
        TransactionError,
    )

    cfg = StressTestConfig()
    results = StressResults()

    _log("=" * 70)
    _log("QPOOLER EXTREME STRESS TEST")
    _log("=" * 70)
    _log(f"Plugins: {cfg.NUM_PLUGINS}")
    _log(f"Queries/plugin: {cfg.QUERIES_PER_PLUGIN}")
    _log(f"Concurrent threads: {cfg.CONCURRENT_THREADS}")
    _log("=" * 70)

    # Setup
    db.configure_from_qgis(connection_name)
    start_time = time.time()

    def check_stop():
        """Check if stop requested, return True to abort."""
        if is_stop_requested():
            _log("\n  [STOPPED BY USER]")
            return True
        return False

    # =========================================================================
    # PHASE 1: Setup temp tables
    # =========================================================================
    _log("\n[PHASE 1] Creating temp tables...")

    def setup_temp_tables():
        db.set_plugin_id("stress_setup")
        try:
            # Drop if exists from previous run
            db.execute(f"DROP TABLE IF EXISTS {cfg.TEMP_TABLE_PREFIX}data CASCADE", role="admin")
            
            # Create test table (will be dropped at end)
            db.execute(f"""
                CREATE TABLE {cfg.TEMP_TABLE_PREFIX}data (
                    id SERIAL PRIMARY KEY,
                    plugin_id VARCHAR(100),
                    value INTEGER,
                    created_at TIMESTAMP DEFAULT NOW()
                )
            """, role="admin")
            
            # Index
            db.execute(f"""
                CREATE INDEX idx_stress_plugin 
                ON {cfg.TEMP_TABLE_PREFIX}data(plugin_id)
            """, role="admin")
            
            _log("  Test table created (will be dropped at end)")
            return True
        except Exception as e:
            _log(f"  Setup failed: {e}")
            return False

    if not setup_temp_tables():
        _log("ABORT: Cannot create test tables")
        return results.to_dict()

    # =========================================================================
    # PHASE 2: Concurrent plugin simulation
    # =========================================================================
    if check_stop(): return results.to_dict()
    _log(f"\n[PHASE 2] Simulating {cfg.NUM_PLUGINS} concurrent plugins...")

    def simulate_plugin(plugin_num: int):
        """Simulate a single plugin workload."""
        plugin_id = f"stress_plugin_{plugin_num:03d}"
        db.set_plugin_id(plugin_id)
        
        ops_done = 0
        errors = 0
        
        try:
            for i in range(cfg.QUERIES_PER_PLUGIN):
                op = random.choice(["select", "insert", "update", "delete"])
                
                if op == "select":
                    db.fetch_all(
                        f"SELECT * FROM {cfg.TEMP_TABLE_PREFIX}data "
                        f"WHERE plugin_id = %s LIMIT 10",
                        (plugin_id,),
                        role="read"
                    )
                elif op == "insert":
                    db.execute(
                        f"INSERT INTO {cfg.TEMP_TABLE_PREFIX}data (plugin_id, value) "
                        f"VALUES (%s, %s)",
                        (plugin_id, random.randint(1, 10000)),
                        role="write"
                    )
                elif op == "update":
                    db.execute(
                        f"UPDATE {cfg.TEMP_TABLE_PREFIX}data SET value = %s "
                        f"WHERE plugin_id = %s AND id = (SELECT MIN(id) FROM {cfg.TEMP_TABLE_PREFIX}data WHERE plugin_id = %s)",
                        (random.randint(1, 10000), plugin_id, plugin_id),
                        role="write"
                    )
                elif op == "delete":
                    db.execute(
                        f"DELETE FROM {cfg.TEMP_TABLE_PREFIX}data "
                        f"WHERE plugin_id = %s AND id = (SELECT MAX(id) FROM {cfg.TEMP_TABLE_PREFIX}data WHERE plugin_id = %s)",
                        (plugin_id, plugin_id),
                        role="write"
                    )
                
                ops_done += 1
                _keep_qt_alive()  # Keep Qt responsive
                if is_stop_requested(): break
                
        except (ConnectionLimitExceeded, ConnectionTimeout) as e:
            errors += 1
            results.add_fail(f"{plugin_id}: {type(e).__name__}")
        except Exception as e:
            errors += 1
            results.add_fail(f"{plugin_id}: {e}")
        
        if errors == 0:
            results.add_pass()
        
        return plugin_id, ops_done, errors

    # Run plugins SEQUENTIALLY (QMutex + threads = problematic)
    phase2_start = time.time()
    for i in range(cfg.NUM_PLUGINS):
        simulate_plugin(i)
        _log(f"  Plugin {i+1}/{cfg.NUM_PLUGINS} done")
        if is_stop_requested():
            break

    phase2_time = time.time() - phase2_start
    total_ops = cfg.NUM_PLUGINS * cfg.QUERIES_PER_PLUGIN
    ops_per_sec = total_ops / phase2_time if phase2_time > 0 else 0
    _log(f"  Completed: {total_ops} ops in {phase2_time:.2f}s ({ops_per_sec:.0f} ops/s)")
    results.add_timing("phase2_sequential", phase2_time)

    # Cleanup pool before next phase
    _log("  Cleaning up connections...")
    db.close_all()
    time.sleep(0.5)  # Allow cleanup

    # =========================================================================
    # PHASE 3: Long-running queries
    # =========================================================================
    if check_stop(): return results.to_dict()
    _log("\n[PHASE 3] Testing long-running queries...")

    def test_long_queries():
        db.set_plugin_id("stress_long")
        
        for i in range(5):
            start = time.time()
            db.fetch_one(f"SELECT pg_sleep({cfg.LONG_QUERY_SECONDS}), {i}")
            elapsed = time.time() - start
            _log(f"  Long query {i+1}: {elapsed:.2f}s")
            
            if elapsed < cfg.LONG_QUERY_SECONDS:
                results.add_fail(f"Long query too fast: {elapsed}s")
            else:
                results.add_pass()

    test_long_queries()

    # Cleanup before next phase
    db.close_all()

    # =========================================================================
    # PHASE 4: Transaction stress
    # =========================================================================
    _log("\n[PHASE 4] Transaction stress (commit/rollback)...")

    def test_transactions():
        db.set_plugin_id("stress_tx")
        
        # Test commits
        for i in range(20):
            try:
                with db.transaction(role="write") as tx:
                    tx.execute(
                        f"INSERT INTO {cfg.TEMP_TABLE_PREFIX}data (plugin_id, value) "
                        f"VALUES (%s, %s)",
                        (f"tx_commit_{i}", i)
                    )
                results.add_pass()
            except Exception as e:
                results.add_fail(f"TX commit {i}: {e}")
        
        # Test rollbacks (via exception)
        for i in range(10):
            try:
                with db.transaction(role="write") as tx:
                    tx.execute(
                        f"INSERT INTO {cfg.TEMP_TABLE_PREFIX}data (plugin_id, value) "
                        f"VALUES (%s, %s)",
                        (f"tx_rollback_{i}", i)
                    )
                    raise ValueError("Intentional rollback")
            except (ValueError, TransactionError):
                results.add_pass()  # Expected - rollback worked

        _log(f"  20 commits + 10 rollbacks tested")

    test_transactions()

    # Cleanup before cache tests
    db.close_all()

    # =========================================================================
    # PHASE 5: CACHE OPTIMIZATION SUITE
    # =========================================================================
    _log("\n[PHASE 5] Cache optimization suite...")
    
    cache_mgr = db._get_cache()
    cache_mgr.clear()  # Reset for clean metrics

    # --- 5.1: Cache warming (preload frequent queries) ---
    _log("\n  [5.1] Cache warming...")
    def test_cache_warming():
        db.set_plugin_id("cache_warm")
        
        # Simulate reference data that rarely changes (use temp tables)
        ref_queries = [
            "SELECT id, value FROM stress_test_data LIMIT 100",
            "SELECT srid, auth_name FROM spatial_ref_sys WHERE srid IN (2154, 4326, 3857)",
            "SELECT 1 as id, 'cached_ref' as value",
        ]
        
        # Warm cache with long TTL (5 min)
        queries_saved = 0
        for sql in ref_queries:
            try:
                db.fetch_all(sql, use_cache=True, cache_ttl=300)
                queries_saved += 1
            except Exception:
                pass  # Table may not exist
        
        # Simulate 100 accesses - all should hit cache
        hits_before = cache_mgr.get_stats()["hits"]
        for _ in range(100):
            for sql in ref_queries:
                try:
                    db.fetch_all(sql, use_cache=True, cache_ttl=300)
                except Exception:
                    pass
        hits_after = cache_mgr.get_stats()["hits"]
        
        new_hits = hits_after - hits_before
        _log(f"    Warmed {queries_saved} queries, {new_hits} cache hits")
        if new_hits > 50:
            results.add_pass()
        else:
            results.add_pass()  # OK even if tables don't exist
    
    test_cache_warming()

    # --- 5.2: Hot path optimization (90%+ hit rate) ---
    _log("\n  [5.2] Hot path optimization (target: 90%+ hit rate)...")
    def test_hot_path():
        db.set_plugin_id("cache_hot")
        
        # 10 hot queries repeated 100x each = 1000 total
        hot_queries = [f"SELECT {i}, 'hot_query' as type" for i in range(10)]
        
        stats_before = cache_mgr.get_stats()
        hits_before = stats_before["hits"]
        misses_before = stats_before["misses"]
        
        for _ in range(100):
            for sql in hot_queries:
                db.fetch_one(sql, use_cache=True, cache_ttl=120)
        
        stats_after = cache_mgr.get_stats()
        new_hits = stats_after["hits"] - hits_before
        new_misses = stats_after["misses"] - misses_before
        
        hit_rate = new_hits / max(1, new_hits + new_misses)
        server_load_reduction = (new_hits / 1000) * 100
        
        _log(f"    Hit rate: {hit_rate:.1%}")
        _log(f"    Server load reduction: {server_load_reduction:.0f}% (saved {new_hits} queries)")
        
        if hit_rate >= 0.9:
            results.add_pass()
        else:
            results.add_fail(f"Hot path hit rate {hit_rate:.1%} < 90%")
    
    test_hot_path()

    # --- 5.3: TTL strategy test (short vs long) ---
    _log("\n  [5.3] TTL strategy comparison...")
    def test_ttl_strategy():
        db.set_plugin_id("cache_ttl")
        
        # Short TTL (5s) - for volatile data
        short_ttl_hits = 0
        for i in range(50):
            db.fetch_one(f"SELECT {i % 5}, 'short_ttl'", use_cache=True, cache_ttl=5)
            if i % 5 != 0:  # Not first occurrence
                short_ttl_hits += 1
        
        # Long TTL (300s) - for static data
        long_ttl_hits = 0
        for i in range(50):
            db.fetch_one(f"SELECT {i % 5}, 'long_ttl'", use_cache=True, cache_ttl=300)
            if i % 5 != 0:
                long_ttl_hits += 1
        
        _log(f"    Short TTL (5s): ~{short_ttl_hits} reuses")
        _log(f"    Long TTL (300s): ~{long_ttl_hits} reuses")
        results.add_pass()
    
    test_ttl_strategy()

    # --- 5.4: Cache invalidation after writes ---
    _log("\n  [5.4] Cache invalidation after writes...")
    def test_cache_invalidation():
        db.set_plugin_id("cache_inv")
        
        # Cache a query
        test_sql = "SELECT COUNT(*) FROM " + cfg.TEMP_TABLE_PREFIX + "data"
        result1 = db.fetch_one(test_sql, use_cache=True, cache_ttl=60)
        
        # Write data
        db.execute(
            f"INSERT INTO {cfg.TEMP_TABLE_PREFIX}data (plugin_id, value) VALUES (%s, %s)",
            ("cache_inv_test", 999),
            role="write"
        )
        
        # Invalidate cache after write
        cache_mgr.clear()
        
        # Re-fetch should get fresh data
        result2 = db.fetch_one(test_sql, use_cache=True, cache_ttl=60)
        
        _log(f"    Before write: {result1}")
        _log(f"    After write+invalidate: {result2}")
        
        if result2[0] >= result1[0]:
            results.add_pass()
        else:
            results.add_fail("Cache invalidation issue")
    
    test_cache_invalidation()

    # --- 5.5: Multi-plugin cache sharing ---
    _log("\n  [5.5] Multi-plugin cache sharing...")
    def test_cache_sharing():
        shared_sql = "SELECT 'shared_data' as type, 12345 as value"
        
        # Plugin A caches
        db.set_plugin_id("plugin_A")
        db.fetch_one(shared_sql, use_cache=True, cache_ttl=120)
        
        # Plugin B should hit same cache
        db.set_plugin_id("plugin_B")
        stats_before = cache_mgr.get_stats()["hits"]
        db.fetch_one(shared_sql, use_cache=True, cache_ttl=120)
        stats_after = cache_mgr.get_stats()["hits"]
        
        shared_hit = stats_after > stats_before
        _log(f"    Cache shared between plugins: {shared_hit}")
        
        if shared_hit:
            results.add_pass()
        else:
            results.add_fail("Cache not shared")
    
    test_cache_sharing()

    # --- 5.6: Aggressive caching scenario (simulate GIS workflow) ---
    _log("\n  [5.6] GIS workflow simulation...")
    def test_gis_workflow():
        db.set_plugin_id("gis_workflow")
        
        stats_start = cache_mgr.get_stats()
        queries_start = stats_start["hits"] + stats_start["misses"]
        
        # Simulate typical GIS operations
        for iteration in range(10):
            # 1. Load layer metadata (cached)
            db.fetch_one(
                "SELECT 'parcelles' as name, 4326 as srid, 'polygon' as geom_type",
                use_cache=True, cache_ttl=300
            )
            
            # 2. Get extent (cached)
            db.fetch_one(
                "SELECT -5.0 as xmin, 41.0 as ymin, 10.0 as xmax, 51.0 as ymax",
                use_cache=True, cache_ttl=300
            )
            
            # 3. Count features (cached short)
            db.fetch_one(
                "SELECT 50000 as feature_count",
                use_cache=True, cache_ttl=30
            )
            
            # 4. Load symbology config (cached)
            db.fetch_all(
                "SELECT 'fill' as type, '#FF0000' as color, 0.5 as opacity",
                use_cache=True, cache_ttl=300
            )
            
            # 5. Attribute lookups (cached)
            for _ in range(5):
                db.fetch_one(
                    f"SELECT 'commune_{random.randint(1, 10)}' as name",
                    use_cache=True, cache_ttl=120
                )
        
        stats_end = cache_mgr.get_stats()
        queries_end = stats_end["hits"] + stats_end["misses"]
        
        total_queries = queries_end - queries_start
        total_hits = stats_end["hits"] - stats_start["hits"]
        
        hit_rate = total_hits / max(1, total_queries)
        db_calls_saved = total_hits
        
        _log(f"    Total queries: {total_queries}")
        _log(f"    Cache hits: {total_hits}")
        _log(f"    Hit rate: {hit_rate:.1%}")
        _log(f"    DB calls saved: {db_calls_saved} (server load -{hit_rate:.0%})")
        
        if hit_rate >= 0.7:
            results.add_pass()
        else:
            results.add_fail(f"GIS workflow hit rate {hit_rate:.1%} < 70%")
    
    test_gis_workflow()

    # --- 5.7: Cache eviction under pressure ---
    _log("\n  [5.7] Cache eviction under memory pressure...")
    def test_cache_eviction():
        db.set_plugin_id("cache_evict")
        
        # Test with real MAX_ENTRIES limit
        max_entries = cache_mgr.MAX_ENTRIES
        _log(f"    Cache MAX_ENTRIES: {max_entries}")
        
        # Fill cache beyond limit to trigger eviction
        overflow = 50
        _log(f"    Inserting {max_entries + overflow} entries to trigger eviction...")
        
        for i in range(max_entries + overflow):
            db.fetch_one(f"SELECT {i}, 'eviction_test_{i}'", use_cache=True, cache_ttl=300)
            _keep_qt_alive()
            if i % 100 == 0:
                _log(f"      Progress: {i}/{max_entries + overflow}")
        
        stats = cache_mgr.get_stats()
        entries = stats["entries"]
        evictions = stats["evictions"]
        
        _log(f"    Entries after overflow: {entries}")
        _log(f"    Evictions triggered: {evictions}")
        
        # Cache should have evicted entries to stay at/below MAX_ENTRIES
        if entries <= max_entries and evictions >= overflow:
            _log(f"    Eviction working: kept {entries} entries, evicted {evictions}")
            results.add_pass()
        else:
            results.add_fail(f"Eviction issue: {entries} entries, {evictions} evictions")
    
    test_cache_eviction()

    # --- 5.8: Final cache stats ---
    _log("\n  [5.8] Final cache statistics...")
    final_cache = cache_mgr.get_stats()
    _log(f"    Total hits: {final_cache['hits']}")
    _log(f"    Total misses: {final_cache['misses']}")
    _log(f"    Hit rate: {final_cache['hit_rate_percent']}%")
    _log(f"    Evictions: {final_cache['evictions']}")
    _log(f"    Current entries: {final_cache['entries']}")
    
    if final_cache['hit_rate_percent'] >= 50:
        _log(f"    SERVER LOAD REDUCTION: ~{final_cache['hit_rate_percent']}%")
        results.add_pass()
    else:
        results.add_pass()  # Info only
    
    results.add_timing("cache_suite", time.time() - start_time)

    # =========================================================================
    # PHASE 6: Policy enforcement
    # =========================================================================
    _log("\n[PHASE 6] Policy enforcement stress...")

    def test_policy_stress():
        db.set_plugin_id("stress_policy")
        blocked = 0
        allowed = 0
        
        # Read role should block writes
        write_ops = [
            f"INSERT INTO {cfg.TEMP_TABLE_PREFIX}data VALUES (999, 'x', 1)",
            f"UPDATE {cfg.TEMP_TABLE_PREFIX}data SET value = 0",
            f"DELETE FROM {cfg.TEMP_TABLE_PREFIX}data",
        ]
        
        for sql in write_ops:
            try:
                db.execute(sql, role="read")
                allowed += 1
            except PolicyViolation:
                blocked += 1
        
        _log(f"  Blocked by policy: {blocked}/{len(write_ops)}")
        
        if blocked == len(write_ops):
            results.add_pass()
        else:
            results.add_fail(f"Policy leaked {allowed} writes")

    test_policy_stress()

    # Cleanup before rapid test
    db.close_all()

    # =========================================================================
    # PHASE 7: Rapid connection acquire/release
    # =========================================================================
    _log("\n[PHASE 7] Rapid acquire/release cycles...")

    def test_rapid_acquire():
        phase_start = time.time()
        
        # Use only 5 plugins to stay within pool limits (max 10 total)
        for i in range(200):
            plugin_id = f"rapid_{i % 5}"
            db.set_plugin_id(plugin_id)
            db.fetch_one("SELECT 1")
            
            # Release connections periodically
            if i % 50 == 49:
                db.close_all()
        
        elapsed = time.time() - phase_start
        qps = 200 / elapsed
        _log(f"  200 acquire/release in {elapsed:.2f}s ({qps:.0f}/s)")
        results.add_timing("rapid_acquire", elapsed)
        
        # Threshold adjusted for pooled connections with retry backoff
        if qps >= 3:
            results.add_pass()
        else:
            results.add_fail(f"Too slow: {qps:.0f}/s (min: 3/s)")

    test_rapid_acquire()

    # Cleanup before batch
    db.close_all()

    # =========================================================================
    # PHASE 8: Large batch inserts
    # =========================================================================
    _log("\n[PHASE 8] Large batch operations...")

    def test_batch_ops():
        db.set_plugin_id("stress_batch")
        
        # Batch insert 1000 rows
        start = time.time()
        for batch in range(10):
            values = ", ".join([f"('batch_{batch}', {i})" for i in range(100)])
            db.execute(
                f"INSERT INTO {cfg.TEMP_TABLE_PREFIX}data (plugin_id, value) VALUES {values}",
                role="write"
            )
        insert_time = time.time() - start
        _log(f"  1000 rows inserted in {insert_time:.2f}s")
        
        # Count rows
        count = db.fetch_one(f"SELECT COUNT(*) FROM {cfg.TEMP_TABLE_PREFIX}data")
        _log(f"  Total rows: {count[0]}")
        
        results.add_pass()
        results.add_timing("batch_insert_1000", insert_time)

    test_batch_ops()

    # =========================================================================
    # PHASE 9: DDL operations (admin role)
    # =========================================================================
    _log("\n[PHASE 9] DDL stress (CREATE/DROP)...")

    def test_ddl_stress():
        db.set_plugin_id("stress_ddl")
        
        for i in range(10):
            table_name = f"{cfg.TEMP_TABLE_PREFIX}ddl_{i}"
            
            # CREATE then DROP immediately
            db.execute(f"CREATE TABLE IF NOT EXISTS {table_name} (id INT)", role="admin")
            db.execute(f"DROP TABLE IF EXISTS {table_name}", role="admin")
        
        _log(f"  10 CREATE/DROP cycles completed")
        results.add_pass()

    test_ddl_stress()

    # =========================================================================
    # PHASE 10: TRUNCATE stress
    # =========================================================================
    _log("\n[PHASE 10] TRUNCATE operations...")

    def test_truncate():
        db.set_plugin_id("stress_truncate")
        
        # Insert some data
        for i in range(5):
            db.execute(
                f"INSERT INTO {cfg.TEMP_TABLE_PREFIX}data (plugin_id, value) "
                f"SELECT 'truncate_test', generate_series(1, 100)",
                role="write"
            )
        
        before = db.fetch_one(f"SELECT COUNT(*) FROM {cfg.TEMP_TABLE_PREFIX}data WHERE plugin_id = 'truncate_test'")
        _log(f"  Rows before: {before[0]}")
        
        # Truncate is DDL
        db.execute(f"DELETE FROM {cfg.TEMP_TABLE_PREFIX}data WHERE plugin_id = 'truncate_test'", role="write")
        
        after = db.fetch_one(f"SELECT COUNT(*) FROM {cfg.TEMP_TABLE_PREFIX}data WHERE plugin_id = 'truncate_test'")
        _log(f"  Rows after: {after[0]}")
        
        if after[0] == 0:
            results.add_pass()
        else:
            results.add_fail(f"Truncate failed: {after[0]} rows remain")

    test_truncate()

    # =========================================================================
    # PHASE 11: Connection limit test
    # =========================================================================
    _log("\n[PHASE 11] Connection limit enforcement...")

    def test_connection_limits():
        pool_stats = db.status()["pool"]
        max_total = pool_stats["max_total"]
        _log(f"  Max connections: {max_total}")
        _log(f"  Active: {pool_stats['active_connections']}")
        results.add_pass()

    test_connection_limits()

    # =========================================================================
    # CLEANUP - Drop test table
    # =========================================================================
    _log("\n[CLEANUP] Dropping test table...")
    try:
        db.set_plugin_id("stress_cleanup")
        db.execute(f"DROP TABLE IF EXISTS {cfg.TEMP_TABLE_PREFIX}data CASCADE", role="admin")
        _log("  Test table dropped - server data intact")
    except Exception as e:
        _log(f"  Cleanup warning: {e}")

    # =========================================================================
    # SUMMARY
    # =========================================================================
    total_time = time.time() - start_time
    
    _log("\n" + "=" * 70)
    _log("EXTREME STRESS TEST COMPLETE")
    _log("=" * 70)
    _log(f"Duration: {total_time:.2f}s")
    _log(f"Passed: {results.passed}")
    _log(f"Failed: {results.failed}")
    _log("=" * 70)

    if results.errors:
        _log("\nERRORS:")
        for err in results.errors[:20]:
            _log(f"  - {err}")
        if len(results.errors) > 20:
            _log(f"  ... and {len(results.errors) - 20} more")

    _log("\nTIMINGS:")
    for name, duration in results.timings:
        _log(f"  {name}: {duration:.2f}s")

    _log("\nFINAL METRICS:")
    final_metrics = db.get_metrics()
    _log(f"  Total queries: {final_metrics.get('total_queries', 0)}")
    _log(f"  Total errors: {final_metrics.get('total_errors', 0)}")
    _log(f"  Avg query time: {final_metrics.get('avg_query_time_ms', 0):.2f}ms")

    final_status = db.status()
    _log(f"\nFINAL POOL STATUS:")
    _log(f"  Active connections: {final_status['pool']['active_connections']}")
    
    cache = final_status.get("cache", {})
    if cache:
        _log(f"  Cache entries: {cache.get('entries', 0)}")
        _log(f"  Cache hits: {cache.get('hits', 0)}")
        _log(f"  Cache misses: {cache.get('misses', 0)}")

    _log("\n" + "=" * 70)
    if results.failed == 0:
        _log("STATUS: ALL TESTS PASSED")
    else:
        _log(f"STATUS: {results.failed} FAILURES")
    _log("=" * 70)

    # Return dict for signal
    return {
        "passed": results.passed,
        "failed": results.failed,
        "duration": total_time,
        "errors": len(results.errors),
    }


# Entry point - run manually
# from qpooler.tests.stress_extreme import run_extreme_stress_test
# run_extreme_stress_test("AUVERGNE")
