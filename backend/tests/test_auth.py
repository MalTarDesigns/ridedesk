import pytest

from ridedesk.auth import hash_password, hash_token, normalize_email, verify_password


def test_a_hashed_password_verifies_and_a_wrong_one_does_not() -> None:
    stored = hash_password("correct horse battery")

    assert verify_password("correct horse battery", stored)
    assert not verify_password("correct horse batterY", stored)


def test_the_same_password_hashes_differently_each_time() -> None:
    # A random salt per password, so equal passwords do not share a hash.
    assert hash_password("same password here") != hash_password("same password here")


def test_the_stored_hash_does_not_contain_the_password() -> None:
    assert "plain secret" not in hash_password("plain secret")


@pytest.mark.parametrize("stored", ["", "bcrypt$abc", "scrypt$1$2$3$not-base64!$x", "scrypt$x"])
def test_a_malformed_stored_hash_never_verifies(stored: str) -> None:
    assert not verify_password("anything", stored)


def test_emails_compare_without_case_or_surrounding_spaces() -> None:
    assert normalize_email("  Owner@Example.COM ") == "owner@example.com"


def test_a_token_hash_is_stable_and_hides_the_token() -> None:
    assert hash_token("abc") == hash_token("abc")
    assert hash_token("abc") != hash_token("abd")
    assert "abc" not in hash_token("abc")
