import pytest

from invoice_intake.bank_lines import find_accounts, has_other_account


@pytest.mark.parametrize(
    ("line", "found"),
    [
        ("Pay to GB00 TEST 0000 0000 0001", ("GB00 TEST 0000 0000 0001",)),
        ("IBAN:DE00TEST000000000002.", ("DE00TEST000000000002",)),
        ("gb00 test 0000 0000 0001 BIC TESTGB2L", ("gb00 test 0000 0000 0001",)),
        ("Pay GB00 TEST 0000 0000 0001 with thanks", ("GB00 TEST 0000 0000 0001",)),
        ("old GB00TEST00000001, new GB00TEST99999999", ("GB00TEST00000001", "GB00TEST99999999")),
        ("Invoice HL-05012 of 12/04/2026, total 1,234.50", ()),
        ("Load PH001234 2026", ()),
    ],
)
def test_account_numbers(line: str, found: tuple[str, ...]) -> None:
    assert tuple(account for account, _ in find_accounts([line])) == found


@pytest.mark.parametrize(
    ("lines", "explained", "expected"),
    [
        (["Please use our new account 12345678"], [], True),
        (["Sort code 10-20-30"], [], True),
        (["Our new bank is", "Account holder X, 12 34 56 78"], [], True),
        (["Remit to account TEST-ACCT-000003"], ["TEST-ACCT-000003"], False),
        (["Remit to account TEST-ACCT-000003"], [], True),
        (["Quote PH001234 when you pay to our bank"], ["PH001234"], False),
        (["Pay to our bank by 2026-05-30"], [], False),
        (["Call 020 7946 0000"], [], False),
        (["Bank holiday hours apply", "Total 1,234.50"], [], False),
    ],
)
def test_a_number_near_a_bank(lines: list[str], explained: list[str], expected: bool) -> None:
    assert has_other_account(lines, explained) is expected
