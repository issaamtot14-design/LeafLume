from ..net import Net

API = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"


async def mobile(net: Net, url: str) -> int | None:
    if not net.s.psi_key:
        return None
    async with net.lock("psi:" + url):
        saved = net.cache.get("psi", url)
        if saved:
            return int(saved["score"])
        data = await net.request(
            "psi",
            API,
            {
                "url": url,
                "strategy": "mobile",
                "category": "performance",
                "fields": "lighthouseResult/categories/performance/score",
                "key": net.s.psi_key.get_secret_value(),
            },
        )
        value = (
            data.get("lighthouseResult", {}).get("categories", {}).get("performance", {}).get("score")
        )
        if value is None:
            return None
        score = round(float(value) * 100)
        net.cache.put("psi", url, {"score": score}, net.s.ttl["psi"])
        return score
