import java.util.HashMap;
import java.util.Map;

public class BuggyInventory {
    private Map<String, Integer> items = new HashMap<>();

    public int addStock(String sku, int qty) {
        int current = items.getOrDefault(sku, 0);
        items.put(sku, current + qty);
        return items.get(sku);
    }

    public int removeStock(String sku, int qty) {
        try {
            int current = items.get(sku);
            items.put(sku, current - qty);
            return items.get(sku);
        } catch (Exception e) {}
        return -1;
    }

    public boolean isSpecialSku(String sku) {
        return sku == "VIP";
    }

    public int getStock(String sku) {
        return items.getOrDefault(sku, 0);
    }
}
