"""The acceptance report written from the knowledge and the last runs (docs/specs/35 §12.8)."""

from app.docstudio import acceptance, kb


def test_the_report_is_filled_from_what_there_is() -> None:
    items = [
        kb.make_item(kind="module", key="tai-khoan", title="Tài khoản"),
        kb.make_item(kind="function", key="tai-khoan/dang-nhap", title="Đăng nhập | SSO"),
        kb.make_item(kind="function", key="tai-khoan/quen", title="Quên mật khẩu"),
        kb.make_item(kind="rule", key="tai-khoan/dang-nhap/r-r1", title="Khoá", code="R1"),
    ]
    login = acceptance.Tally()
    for status in ("passed", "passed", "failed", None, "blocked"):
        login.add(status)
    text, warnings = acceptance.body(
        project="OMICX",
        title="Biên bản nghiệm thu - Tài khoản",
        items=items,
        version=3,
        basis=acceptance.Basis([("BRD", 7, "BRD Tài khoản")]),
        tallies={"tai-khoan/dang-nhap": login},
        today="02/01/2027",
    )
    assert text.startswith("# Biên bản nghiệm thu - Tài khoản\n")
    assert "| Căn cứ | BRD #7 BRD Tài khoản |" in text and "| Kho nghiệp vụ | v3 |" in text
    assert "| 1 | Tài khoản | Đăng nhập \\| SSO | 1 |" in text
    assert "| Đăng nhập \\| SSO | 5 | 2 | 1 | 1 | 1 |" in text
    assert "| Quên mật khẩu | | | | | |" in text  # nothing in Testcase: left for a person
    assert "| **Tổng** | 5 | 2 | 1 | 1 | 1 |" in text
    assert acceptance.CONCLUSION in text
    assert any("Quên mật khẩu" in w for w in warnings) and any(
        "1 test case Fail" in w for w in warnings
    )


def test_nothing_to_rest_on_is_said() -> None:
    text, warnings = acceptance.body(
        project="P",
        title="T",
        items=[],
        version=None,
        basis=acceptance.Basis(),
        tallies={},
        today="01/01/2027",
    )
    assert f"| Căn cứ | {acceptance.BLANK} |" in text and "| **Tổng** | 0 | 0 | 0 | 0 | 0 |" in text
    assert any("Chưa có BRD" in w for w in warnings)


def test_an_upload_is_a_basis_only_where_it_hangs() -> None:
    """38 §12: as in the library's coverage, a BRD uploaded at a module is the module's."""
    fn, module = "tai-khoan/dang-nhap", "tai-khoan"
    assert acceptance.rests_on([module], [module], imported=True)
    assert acceptance.rests_on([module], [fn], imported=True)  # inside the report's module
    assert not acceptance.rests_on([fn], [module], imported=True)
    assert not acceptance.rests_on([fn], ["tai-khoan-khac"], imported=True)
    assert not acceptance.rests_on([fn], [], imported=True)  # hung nowhere
    assert acceptance.rests_on([], [], imported=True)  # the report about everything
    # One generated from the module is about its functions too, as before.
    assert acceptance.rests_on([fn], [module], imported=False)
    assert acceptance.rests_on([fn], [], imported=False)
    assert not acceptance.rests_on([fn], ["don-hang"], imported=False)
