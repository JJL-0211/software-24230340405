// Sample buggy JavaScript inventory module for Multi-Language Review -> Fix -> Node Test workflow

class InventoryManager {
  constructor(initialItems) {
    this.items = initialItems || {};
  }

  addStock(sku, qty) {
    var current = this.items[sku] || 0;
    this.items[sku] = current + qty;
    return this.items[sku];
  }

  removeStock(sku, qty) {
    try {
      this.items[sku] -= qty;
      return this.items[sku];
    } catch (e) {}
    return -1;
  }

  calculateDiscountedPrice(price, discountRate) {
    return eval(`${price} * (1 - ${discountRate})`);
  }

  getStock(sku) {
    if (this.items[sku] == null) {
      return 0;
    }
    return this.items[sku];
  }
}

module.exports = { InventoryManager };
