import logging
import re

import httpx
from bs4 import BeautifulSoup

from api.exceptions import TJRSUpstreamError

logger = logging.getLogger()


def remove_blank_space(txt: str) -> str:
    """Collapses repeated whitespace into single spaces.

    Args:
        txt (str): Text to clean.

    Returns:
        str: Text without extra whitespace.
    """
    array = txt.split()
    return " ".join(array).strip()


def remove_special_characters(text: str) -> str:
    """Removes special characters from a text.

    Args:
        text (str): Text to clean.

    Returns:
        str: Text without special characters.
    """
    cleaned_text = text
    cleaned_text = re.sub(
        r"[\\\/,;<>\.\?\/\!\*\-\+\_\=\@\#%:\(\)" "]+", "", cleaned_text
    )
    cleaned_text = re.sub(r"\(\)", "", cleaned_text)
    cleaned_text = re.sub(r"\s{2,}", " ", cleaned_text)
    cleaned_text = re.sub(r"^\s+", "", cleaned_text)
    cleaned_text = re.sub(r"\s+$", "", cleaned_text)
    return cleaned_text


def extract_district_code(npu: str) -> str:
    """Extracts the judicial district code from the NPU (unified case number).

    Args:
        npu (str): Case number.

    Returns:
        str: District code (comarca), without leading zeros.
    """
    # The court's API requires the code without leading zeros
    district_code = str(int(npu[-4:]))

    return district_code


def build_process_url(npu: str, district_code: str) -> str:
    """Builds the URL of the basic data and parties.

    Args:
        npu (str): Case number.
        district_code (str): Code of the case's judicial district.

    Returns:
        str: URL ready to be requested.
    """
    return f"https://consulta-processual-service.tjrs.jus.br/api/consulta-service/v1/consultaProcesso?numeroProcesso={npu}&codComarca={district_code}"


def build_movements_url(npu: str, district_code: str) -> str:
    """Builds the URL of the case movements.

    Args:
        npu (str): Case number.
        district_code (str): Code of the case's judicial district.

    Returns:
        str: URL ready to be requested.
    """
    return f"https://consulta-processual-service.tjrs.jus.br/api/consulta-service/v1/consultaMovimentacao?numeroProcesso={npu}&codComarca={district_code}"


async def find_main_js() -> str:
    """Finds the current main.js file of the court's site.

    Returns:
        str: Full URL of main.js, or None when the page does not reference it.
    """

    url_base = "https://consulta.tjrs.jus.br/consulta-processual/"
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.get(url_base)
        html = response.text
    soup = BeautifulSoup(html, "html.parser")

    # Look for the bundle whose path contains 'main.'
    scripts = [script["src"] for script in soup.find_all("script", src=True)]
    main_script_url = next((s for s in scripts if "main." in s), None)

    if main_script_url:
        # Relative paths are joined to the base URL
        full_url = (
            main_script_url
            if main_script_url.startswith("http")
            else url_base + main_script_url
        )
        return full_url


async def find_obfuscate_and_extract_big_int() -> tuple:
    """Finds the obfuscation function in main.js and extracts its two constants.

    Returns:
        list[str]: Arguments of the BigInt() calls, in the order they appear.

    Raises:
        Exception: The function was not found.
        TJRSUpstreamError: The function has fewer than two constants.
    """

    main_js_url = await find_main_js()
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.get(main_js_url)

    js_code = response.text

    match = re.search(
        r"obfuscation\s*\([^)]*\)\s*\{[\s\S]*?BigInt\s*\(\s*\d+\s*\)[\s\S]*?BigInt\s*\(\s*\d+\s*\)",
        js_code,
    )
    if not match:
        raise Exception("obfuscation function not found")
    obfuscate_code = match.group(0)

    big_ints = re.findall(r"BigInt\s*\(\s*(\d+)\s*\)", obfuscate_code)
    if len(big_ints) < 2:
        logger.error(
            f"Critical: the JS structure changed. Found only {len(big_ints)} BigInt constants."
        )
        raise TJRSUpstreamError(
            "The court's obfuscation logic changed and the scraper needs a manual update."
        )

    return big_ints


def normalize_npu_to_20_digits(npu: str) -> str:
    """Accepts an NPU with or without punctuation, even without the leading zeros of
    the sequence number.

    Returns a string with 20 digits (CNJ standard).
    """
    if not isinstance(npu, str):
        raise ValueError("NPU must be a string")

    digits = re.sub(r"\D+", "", npu)

    # Already complete
    if len(digits) == 20:
        return digits

    # Punctuated format: split it into its blocks

    m = re.match(r"^\s*(\d{1,7})-(\d{2})\.(\d{4})\.(\d)\.(\d{2})\.(\d{4})\s*$", npu)
    if m:
        seq, check_digits, year, branch, court, origin_unit = m.groups()
        seq = seq.zfill(7)  # pad with leading zeros
        return f"{seq}{check_digits}{year}{branch}{court}{origin_unit}"

    # Digits only, but missing the leading zeros of the sequence number
    # (19 digits or fewer): pad on the left up to 20
    if len(digits) < 20:
        return digits.zfill(20)

    raise ValueError("Invalid NPU (unexpected length)")


def calculate_check_digits(digits: str) -> str:
    """CNJ algorithm (mod 97):
    - take the 20 digits
    - build NNNNNNN + YYYYJTROOOO + "00" (drops the check digits, appends 00)
    - check digits = 98 - (base % 97)
    """
    base = digits[:7] + digits[9:] + "00"
    check_digits = 98 - (int(base) % 97)
    return f"{check_digits:02d}"


def format_cnj(digits: str) -> str:
    # expects exactly 20 digits
    """Formats a sequence of 20 digits in the CNJ standard.

    Args:
        digits (str): NPU with exactly 20 digits.

    Returns:
        str: NPU in the format NNNNNNN-DD.YYYY.J.TR.OOOO.
    """
    return f"{digits[:7]}-{digits[7:9]}.{digits[9:13]}.{digits[13]}.{digits[14:16]}.{digits[16:20]}"


def is_valid_npu(npu: str) -> bool:
    """Validates the check digits of an NPU in the CNJ standard.

    Args:
        npu (str): Case number, with or without punctuation.

    Returns:
        bool: True when the NPU has 20 digits and valid check digits.
    """
    digits = "".join(char for char in npu if char.isdigit())

    if len(digits) != 20:
        return False

    given_check_digits = digits[7:9]
    expected_check_digits = calculate_check_digits(digits)

    return given_check_digits == expected_check_digits
