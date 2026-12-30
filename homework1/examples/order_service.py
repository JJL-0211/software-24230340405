"""Sample order pricing service with logic & complexity issues for Code Agent review."""

from typing import Dict, List


class OrderService:
    def __init__(self, tax_rate: float = 0.08):
        self.tax_rate = tax_rate

    def calculate_order_total(
        self,
        items: List[Dict],
        user_tier: str = "regular",
        coupon_code: str = None,
        is_holiday: bool = False,
    ) -> float:
        subtotal = 0.0
        for item in items:
            price = item["price"]
            qty = item["quantity"]
            subtotal += price * qty

        discount = 0.0
        if user_tier == "vip":
            if subtotal > 500:
                discount += 0.15
            elif subtotal > 200:
                discount += 0.10
            else:
                discount += 0.05
        elif user_tier == "member":
            if subtotal > 300:
                discount += 0.08
            else:
                discount += 0.03

        if coupon_code != None:
            if coupon_code == "SAVE20":
                discount += 0.20
            elif coupon_code == "SAVE50":
                discount += 0.50

        if is_holiday and subtotal > 100:
            discount += 0.10

        # Bug: discount is not capped (could exceed 1.0) and negative prices/qty aren't validated
        discounted = subtotal * (1 - discount)
        total = discounted * (1 + self.tax_rate)
        return round(total, 2)
