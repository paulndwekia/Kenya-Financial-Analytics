"""Pure CBK refresh status rules, independent of heavy data-ingestion dependencies."""


def is_tbill_feed_healthy(tb_import_succeeded: bool, synchronized_records: int) -> bool:
    """Existing rows must not mask a failed upstream Treasury-bill import."""
    return bool(tb_import_succeeded and synchronized_records > 0)


def determine_refresh_status(fx_ok: bool, tb_ok: bool) -> str:
    """Return SUCCESS only when both required CBK feeds completed successfully."""
    if fx_ok and tb_ok:
        return "SUCCESS"
    if fx_ok or tb_ok:
        return "PARTIAL"
    return "FAILED"
