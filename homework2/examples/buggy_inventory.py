"""Sample buggy inventory module for Homework 2 Review -> Fix -> Parallel(Test, Doc) workflow."""

import json


class InventoryManager:
    def __init__(self, initial_items={}):
        self.items = initial_items

    def add_stock(self, sku, qty):
        if sku in self.items:
            self.items[sku] = self.items[sku] + qty
        else:
            self.items[sku] = qty
        return self.items[sku]

    def remove_stock(self, sku, qty):
        try:
            self.items[sku] -= qty
            return self.items[sku]
        except:
            return -1

    def calculate_discounted_price(self, price, discount_rate):
        return eval(f"{price} * (1 - {discount_rate})")

    def get_stock(self, sku):
        if self.items.get(sku) == None:
            return 0
        return self.items[sku]
