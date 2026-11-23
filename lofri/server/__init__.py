"""Local web server package.

Import ``lofri.server.app`` directly: re-exporting it here would make every
``lofri.server.*`` submodule pull in FastAPI and the scheduler that depends on it.
"""
