import argparse
import re
import warnings

import requests


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--bond-code", default="1905238.IB")
    parser.add_argument(
        "--base-url",
        default="https://114.80.154.45/Wind.BondData.Web/Debentures/cashFlow.html",
    )
    args = parser.parse_args()

    warnings.filterwarnings("ignore")
    url = f"{args.base_url}?Version=2&BondCode={args.bond_code}"
    text = requests.get(url, timeout=20, verify=False).text

    print("URL", url)
    print("JS")
    js_sources = re.findall(r'src="([^"]+)"', text) + re.findall(r'src:"([^"]+)"', text)
    for src in js_sources:
        print(src)

    print("CSS")
    css_sources = re.findall(r'href="([^"]+)"', text) + re.findall(
        r'href:"([^"]+)"', text
    )
    for href in css_sources:
        print(href)

    print("HITS")
    for needle in ["cash", "Cash", "Flow", "BondCode", "api", "Api", "service"]:
        pos = text.find(needle)
        print(needle, pos)
        if pos >= 0:
            start = max(0, pos - 120)
            end = min(len(text), pos + 240)
            print(text[start:end])
            print("---")


if __name__ == "__main__":
    main()
