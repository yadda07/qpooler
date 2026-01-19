# qpooler

**Pool de connexions PostgreSQL centralise pour plugins QGIS.**

---

## Le Probleme

Sans qpooler, chaque plugin QGIS cree ses propres connexions PostgreSQL:

```
Plugin A → 5 connexions
Plugin B → 5 connexions  
Plugin C → 5 connexions
────────────────────────
Total: 15+ connexions (serveur surchargé)
```

Chaque requete = nouvelle connexion = 50-200ms de latence.

---

## La Solution

Avec qpooler, tous les plugins partagent un pool optimise:

```
Plugin A ─┐
Plugin B ─┼──► qpooler (max 10 conn) ──► PostgreSQL
Plugin C ─┘
```

| Avant (sans qpooler) | Apres (avec qpooler) |
|----------------------|----------------------|
| 15+ connexions | 3-4 connexions |
| 50-200ms/requete | 0ms (reutilisation) |
| Pas de cache | 84% cache hit rate |
| Pas de limite | Protection serveur |
| Pas de metriques | Stats par plugin |

---

## Fonctionnalites

- **Pool de connexions** - 1 connexion par plugin, reutilisation automatique
- **Cache SQL** - TTL configurable, invalidation LISTEN/NOTIFY
- **Policy Engine** - Controle read/write/admin par plugin
- **Metriques** - Queries, temps, erreurs par plugin
- **SQL Helpers** - Builders SQL et PostGIS
- **Transactions** - Savepoints, rollback automatique

## Compatibilite

| QGIS | Python | Status |
|------|--------|--------|
| 3.28 LTS | 3.9+ | Teste |
| 3.34 | 3.10+ | Compatible |
| 3.42 | 3.12+ | Compatible |

## Installation

Le plugin est dans le dossier plugins QGIS:
```
%APPDATA%\QGIS\QGIS3\profiles\default\python\plugins\qpooler\
```

Dependance: `psycopg2` (inclus dans QGIS).

## Usage rapide

```python
from qpooler import db

# Config depuis connexion QGIS existante
db.configure_from_qgis("ma_connexion")
db.set_plugin_id("mon_plugin")

# Queries
rows = db.fetch_all("SELECT * FROM ma_table WHERE active = %s", (True,))
row = db.fetch_one("SELECT COUNT(*) FROM ma_table")

# Avec cache (60s TTL)
rows = db.fetch_all("SELECT * FROM ref_table", use_cache=True, cache_ttl=60)

# Transaction
with db.transaction(role="write") as tx:
    tx.execute("INSERT INTO logs (msg) VALUES (%s)", ("hello",))
```

## API Reference

### Configuration

```python
# Depuis connexion QGIS
db.configure_from_qgis("nom_connexion")

# Ou DSN manuel
db.configure(dsn="host=localhost dbname=gis user=postgres")

# Definir le plugin_id (obligatoire)
db.set_plugin_id("mon_plugin")

# Lister connexions QGIS disponibles
connections = db.list_qgis_connections()
```

### Queries

```python
# SELECT multiple rows
rows = db.fetch_all(sql, params=None, role="read", use_cache=False, cache_ttl=60)

# SELECT single row
row = db.fetch_one(sql, params=None, role="read")

# INSERT/UPDATE/DELETE
affected = db.execute(sql, params=None, role="write")
```

### Transactions

```python
with db.transaction(role="write") as tx:
    tx.execute("INSERT INTO t1 VALUES (%s)", (1,))
    tx.execute("INSERT INTO t2 VALUES (%s)", (2,))
    # Commit auto si pas d'exception
    # Rollback auto si exception
```

### Diagnostics

```python
# Status complet
status = db.status()

# Test connexion
ok = db.test_connection()

# Metriques
metrics = db.get_metrics()

# Violations policy
violations = db.get_violations()
```

## SQL Helpers

```python
from qpooler.sql import SQLHelper, SpatialHelper, QueryBuilder

# SELECT simple
sql, params = SQLHelper.select("users", ["id", "name"], "active = %s", (True,))

# PostGIS avec SRID explicite
sql, params = SpatialHelper.st_intersects(
    "parcelles", "geom", "POINT(0 0)", srid=2154
)

# Query builder fluent
sql, params = (QueryBuilder()
    .select("id", "name")
    .from_table("users")
    .where("active = %s", (True,))
    .order_by("name")
    .limit(10)
    .build())
```

## Policy Engine

Controle les operations autorisees par role.

| Role | SELECT | INSERT | UPDATE | DELETE | DDL |
|------|--------|--------|--------|--------|-----|
| read | oui | non | non | non | non |
| write | oui | oui | oui | oui | non |
| admin | oui | oui | oui | oui | oui |

```python
# Query en read-only (bloque INSERT/UPDATE/DELETE)
rows = db.fetch_all("SELECT ...", role="read")

# Query en write
db.execute("INSERT INTO ...", role="write")
```

## Cache

Cache en memoire avec TTL configurable.

```python
# Activer le cache pour une query
rows = db.fetch_all("SELECT * FROM ref", use_cache=True, cache_ttl=120)

# Stats cache
cache_stats = db.status()["cache"]
# {"hits": 10, "misses": 5, "entries": 3}
```

## Metriques

Collecte automatique par plugin.

```python
metrics = db.get_metrics()
# {
#   "total_queries": 150,
#   "total_errors": 2,
#   "plugins": {
#     "mon_plugin": {
#       "queries_executed": 50,
#       "avg_query_time_ms": 45.2,
#       "percentiles": {"p50": 30, "p90": 80, "p99": 150}
#     }
#   }
# }
```

## Configuration avancee

Fichier `qpooler.json` dans le profil QGIS:

```json
{
    "default_dsn": "host=localhost dbname=gis user=postgres",
    "max_connections_per_plugin": 1,
    "max_total_connections": 10,
    "idle_timeout_seconds": 300,
    "connection_timeout_seconds": 30,
    "cleanup_interval_seconds": 60,
    "cache_enabled": true,
    "cache_ttl_seconds": 60,
    
    // PgBouncer-style features
    "server_reset_query": "DISCARD ALL",
    "query_timeout_seconds": 0,
    "idle_transaction_timeout_seconds": 0,
    "transaction_timeout_seconds": 0,
    "min_pool_size": 0,
    "reserve_pool_size": 0,
    "server_lifetime_seconds": 3600,

    // Policy Configuration
    "policy_table_whitelist": [],
    "policy_table_blacklist": ["users", "auth"],
    "policy_rate_limit_per_min": 100
}
```

## Architecture

```
qpooler/
    __init__.py          # Public API: db
    plugin.py            # QGIS lifecycle
    config.py            # JSON config
    connections.py       # QgsSettings reader
    safety.py            # Guards & validation
    core/
        api.py           # DatabaseAPI facade (single source of truth)
        exceptions.py    # Exception hierarchy
    pool/
        manager.py       # PoolManager singleton + Watchdog thread
        connection_wrapper.py
    policy/
        engine.py        # PolicyEngine
        rules.py         # Role/Table/RateLimit
    transaction/
        context.py       # Transaction context & Savepoints
    metrics/
        collector.py
        reporter.py
    cache/
        manager.py       # TTL cache
    sql/
        helpers.py       # SQL builders
        spatial.py       # PostGIS
        builder.py       # Fluent QueryBuilder
```

## Limites vs PgBouncer

qpooler est un pooler **applicatif** interne à QGIS.

- **Scope** : Local au processus QGIS. Ne mutualise pas les connexions entre plusieurs instances QGIS.
- **Connexions** : 1 connexion par `plugin_id` (pas par plugin physique). Si un plugin utilise plusieurs IDs, il consomme plusieurs connexions.
- **Threading** : QGIS est mono-thread (GUI). qpooler utilise un **Watchdog thread** dédié pour le nettoyage et les timeouts, mais l'exécution des requêtes reste synchrone pour la sécurité de l'API QGIS.
- **Concurrence** : Conçu pour éviter le "connection churn" de 50 plugins inactifs, pas pour du haut débit transactionnel concurrent.

## Troubleshooting

### "Connection limit exceeded"
Trop de plugins utilisent qpooler. Augmentez `max_total_connections` ou fermez les plugins inutilises.

### "psycopg2 not available"
Installez psycopg2 dans l'env Python QGIS.

### SSLMode error
qpooler normalise automatiquement les valeurs SSL QGIS vers psycopg2.

## Changelog

### v1.3.0
- **LISTEN/NOTIFY** - Invalidation cache automatique quand PostgreSQL modifie les donnees
- **threading.Lock** - Correction freeze QGIS (remplacement QMutex)
- Stress test 58/59 passed (10 plugins, 500 queries)

### v1.2.0
- PgBouncer features: `server_reset_query`, timeouts
- Logs QGIS uniquement

### v1.1.0
- Integration connexions QGIS natives
- Normalisation sslmode

### v1.0.0
- Pool de connexions, Policy engine, Cache TTL, Metriques, SQL helpers

## License

MIT - Voir fichier LICENSE
