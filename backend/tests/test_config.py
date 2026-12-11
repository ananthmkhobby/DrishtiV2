import pytest

from app.config import Settings, validate_runtime_settings


def _settings(**kw) -> Settings:
    # conftest sets SKIP_AUTH=true in the environment; default it off here.
    kw.setdefault("skip_auth", False)
    return Settings(_env_file=None, **kw)


def test_dev_and_test_skip_validation():
    validate_runtime_settings(_settings(environment="development"))
    validate_runtime_settings(_settings(environment="test", skip_auth=True))


def test_production_rejects_skip_auth():
    with pytest.raises(RuntimeError, match="SKIP_AUTH"):
        validate_runtime_settings(
            _settings(environment="production", skip_auth=True, jwt_secret_key="x" * 40,
                      allowed_origins="https://a.example")
        )


def test_production_rejects_default_or_short_secret():
    for secret in ("change-me-before-production", "short"):
        with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
            validate_runtime_settings(
                _settings(environment="production", jwt_secret_key=secret,
                          allowed_origins="https://a.example")
            )


def test_production_rejects_wildcard_cors():
    with pytest.raises(RuntimeError, match="ALLOWED_ORIGINS"):
        validate_runtime_settings(
            _settings(environment="production", jwt_secret_key="x" * 40, allowed_origins="*")
        )


def test_production_ok_with_safe_config():
    validate_runtime_settings(
        _settings(environment="production", jwt_secret_key="x" * 40, allowed_origins="https://a.example")
    )


def test_demo_mode_only_in_dev_or_test():
    from app import demo
    assert demo.enabled(_settings(environment="development", demo_mode=True))
    assert demo.enabled(_settings(environment="test", demo_mode=True))
    assert not demo.enabled(_settings(environment="production", demo_mode=True))
    assert not demo.enabled(_settings(environment="development", demo_mode=False))
