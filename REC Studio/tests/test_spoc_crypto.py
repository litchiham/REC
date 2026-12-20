from __future__ import annotations

import json

from buaa_rec.spoc_crypto import aes_decrypt, aes_encrypt

CAPTURED_COURSE_PARAM = (
    "D1bW7PmPOmv2COnbJOTmcm72+r23FgihNI1bli8N97xC2f9MY/vV82pYt2fxPZWTO"
    "pBlybAjAXpoXOcWpOE4PMelb5bkbw3IGHlTzL4qHKVFQMTjrtWKFjz+S3p9ebzCz0"
    "+35upZLSo2M+eeRgOM2j7mgHCmhtZcdahuQZwUMMQ="
)


def test_decrypt_known_course_list_param():
    payload = json.loads(aes_decrypt(CAPTURED_COURSE_PARAM))
    assert payload == {
        "sqlid": "id178694544354445a8cfabbe8d7a5dd594c9669eefbd",
        "xnxq": "2026-20271",
        "kcmc": "",
        "pageNum": 1,
        "pageSize": 12,
    }


def test_roundtrip_keeps_unicode_and_punctuation():
    text = '{"xnxq":"2026-20271","kcmc":"复变函数与积分变换","pageNum":2}'
    assert aes_decrypt(aes_encrypt(text)) == text


def test_empty_values_are_empty():
    assert aes_encrypt("") == ""
    assert aes_decrypt("") == ""
