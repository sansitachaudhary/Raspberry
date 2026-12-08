import pytest

from app.core.rate_limit import limiter


@pytest.fixture(autouse=True)
def reset_rate_limits():
    """Every test starts with empty rate-limit counters (TestClient always uses the same IP)."""
    limiter.reset()
    yield
    limiter.reset()