"""Import the FastAPI app with stubbed external drivers to validate route wiring."""
import sys
import types

for name in ("psycopg", "psycopg.rows", "psycopg.types", "psycopg.types.json",
             "psycopg_pool", "redis", "redis.exceptions", "jwt"):
    sys.modules.setdefault(name, types.ModuleType(name))

sys.modules["psycopg.rows"].dict_row = lambda *a, **k: None
sys.modules["psycopg.types.json"].Jsonb = lambda x: x
sys.modules["psycopg"].OperationalError = type("OperationalError", (Exception,), {})


class _Pool:
    def __init__(self, *a, **k):
        pass

    def connection(self):
        raise RuntimeError("stub pool has no connection")


sys.modules["psycopg_pool"].ConnectionPool = _Pool
sys.modules["psycopg_pool"].PoolTimeout = type("PoolTimeout", (Exception,), {})


class _Redis:
    @classmethod
    def from_url(cls, *a, **k):
        return cls()

    def ping(self):
        pass

    def close(self):
        pass


sys.modules["redis"].Redis = _Redis
sys.modules["redis"].RedisError = type("RedisError", (Exception,), {})
sys.modules["redis.exceptions"].RedisError = sys.modules["redis"].RedisError
sys.modules["jwt"].encode = lambda *a, **k: "token"
sys.modules["jwt"].decode = lambda *a, **k: {
    "sub": "00000000-0000-0000-0000-000000000000"}
sys.modules["jwt"].InvalidTokenError = type("InvalidTokenError", (Exception,), {})

sys.path.insert(0, "/workspace/backend")
from src.app import app  # noqa: E402

new_routes = sorted(
    (sorted(route.methods)[0] if getattr(route, "methods", None) else "GET", route.path)
    for route in app.routes
    if "listening" in getattr(route, "path", "") or "correction" in getattr(route, "path", "")
)
for method, path in new_routes:
    print(method, path)
assert len(new_routes) == 8, new_routes
print("ROUTES_OK")
