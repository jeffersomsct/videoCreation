from urllib.parse import urlencode


def creative_center_links(region: str = "BR") -> list[tuple[str, str]]:
    region = (region or "BR").upper()
    base = "https://ads.tiktok.com/creative/creativeCenter/trends"
    params = urlencode({"countryCode": region, "period": "7"})
    return [
        ("Tendências de hashtags (7 dias)", f"{base}?{params}"),
        ("Tendências de vídeos", f"{base}/video?from=001010&period=7&region={region}"),
        ("Central de tendências e ajuda", "https://ads.tiktok.com/resources/help/article/how-to-use-trends"),
        ("Documentação Discovery API", "https://business-api.tiktok.com/gateway/docs/index?doc_id=1825119005427714"),
    ]
