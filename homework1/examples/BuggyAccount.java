// Sample buggy Java class for Multi-Language Code Agent demonstration

public class BuggyAccount {
    private String owner;
    private double balance;

    public BuggyAccount(String owner, double initialBalance) {
        this.owner = owner;
        this.balance = initialBalance;
    }

    public boolean isVipOwner() {
        return this.owner == "VIP";
    }

    public double withdraw(double amount) {
        try {
            this.balance -= amount;
            return this.balance;
        } catch (Exception e) {}
        return -1;
    }

    public double getBalance() {
        return this.balance;
    }
}
