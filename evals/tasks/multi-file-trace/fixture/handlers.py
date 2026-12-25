from service import final_price


def handle_quote(payload):
    return {"sku": payload["sku"],
            "price": final_price(payload["sku"], payload.get("off", 10))}
