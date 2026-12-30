import pytest
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="session", autouse=True)
def qt_app():
    """One full QApplication for all tests; Qt allows only one, and widgets need this kind."""
    yield QApplication.instance() or QApplication([])
