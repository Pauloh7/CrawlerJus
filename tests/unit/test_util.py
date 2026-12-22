from crawler_jus.util import (
    build_movements_url,
    build_process_url,
    extract_district_code,
    remove_special_characters,
)


def test_remove_special_characters():
    assert (
        remove_special_characters("5001646-66.2026.8.21.0008") == "50016466620268210008"
    )


def test_extract_district_code():
    assert extract_district_code("50016466620268210008") == "8"


def test_build_urls():
    npu = "50016466620268210008"
    district_code = "8"
    assert (
        f"https://consulta-processual-service.tjrs.jus.br/api/consulta-service/v1/consultaProcesso?numeroProcesso={npu}&codComarca={district_code}"
        in build_process_url(npu, district_code)
    )
    assert (
        f"https://consulta-processual-service.tjrs.jus.br/api/consulta-service/v1/consultaMovimentacao?numeroProcesso={npu}&codComarca={district_code}"
        in build_movements_url(npu, district_code)
    )
