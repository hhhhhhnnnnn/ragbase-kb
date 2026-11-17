

def test_get_pre_name_file_sinks(settings):
    from app.core.logger import get_logger

    get_logger("alpha").info("msg_a")
    get_logger("beta").info("msg_b")

    assert (settings.logs_dir/ "alpha.log").exists()
    assert (settings.logs_dir/ "beta.log").exists()