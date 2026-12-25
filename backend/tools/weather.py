"""天气查询工具 - 直接调 wttr.in API，不需要 key"""
import httpx
import json


async def get_weather(city: str = "罗田", project_path=None) -> str:
    """查询实时天气和未来3天预报。城市名用中文，如'罗田'、'北京'。"""
    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=True) as client:
            # wttr.in 返回 JSON，format=j1
            r = await client.get(
                f"https://wttr.in/{city}",
                params={"format": "j1", "lang": "zh"},
                headers={"User-Agent": "curl/7.0"},
            )
            data = r.json()

        result = []
        current = data.get("current_condition", [{}])[0]
        result.append(f"【实时】{current.get('lang_zh', [{}])[0].get('value', '')} "
                       f"{current.get('temp_C', '?')}°C "
                       f"体感{current.get('FeelsLikeC', '?')}°C "
                       f"湿度{current.get('humidity', '?')}% "
                       f"风{current.get('winddir16Point', '')}{current.get('windspeedKmph', '?')}km/h")

        for day in data.get("weather", [])[:3]:
            date = day.get("date", "")
            max_t = day.get("maxtempC", "?")
            min_t = day.get("mintempC", "?")
            # 取中午的天气描述
            hours = day.get("hourly", [])
            noon = next((h for h in hours if h.get("time") == "1200"), hours[len(hours)//2] if hours else {})
            desc = noon.get("lang_zh", [{}])[0].get("value", noon.get("weatherDesc", [{}])[0].get("value", ""))
            result.append(f"【{date}】{desc} {min_t}~{max_t}°C")

        return "\n".join(result)
    except Exception as e:
        return f"天气查询失败: {e}。请确认城市名正确。"


get_weather.schema = lambda: {"type": "function", "function": {
    "name": "get_weather",
    "description": "查询实时天气和未来3天预报。问天气时直接用这个，不要用web_search搜。",
    "parameters": {"type": "object", "properties": {"city": {"type": "string", "description": "城市名，如'罗田'、'北京'、'武汉'。默认罗田"}}, "required": []}}}
