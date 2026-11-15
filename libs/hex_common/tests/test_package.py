import hex_common


def test_package_imports_from_workspace():
    assert hex_common.__file__.endswith("hex_common/__init__.py")
