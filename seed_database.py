
import os
from datetime import datetime, timedelta, timezone

from pymongo import MongoClient, ReplaceOne


# =====================================================
# CONFIGURATION
# =====================================================

MONGODB_URI = os.environ["MONGODB_URI"]
DATABASE_NAME = "ecommerce_test"

client = MongoClient(MONGODB_URI)
db = client[DATABASE_NAME]

now = datetime.now(timezone.utc)


# =====================================================
# CUSTOMERS
# =====================================================

customers = [
    {
        "_id": f"CUST{i:03}",
        "name": name,
        "email": f"{name.lower().replace(' ', '.')}@example.com",
        "phone": f"+2010{10000000 + i}",
        "age": 20 + (i * 3) % 35,
        "address": {
            "city": city,
            "country": "Egypt",
            "street": f"Street {i * 5}",
            "postal_code": f"11{i:03}",
        },
        "membership": ["Bronze", "Silver", "Gold"][i % 3],
        "created_at": now - timedelta(days=i * 30),
        "is_active": i != 9,
    }
    for i, (name, city) in enumerate([
        ("Ahmed Hassan", "Cairo"),
        ("Mariam Ali", "Alexandria"),
        ("Omar Khaled", "Giza"),
        ("Sara Mohamed", "Cairo"),
        ("Youssef Ibrahim", "Mansoura"),
        ("Nour Adel", "Tanta"),
        ("Karim Samir", "Cairo"),
        ("Salma Tarek", "Alexandria"),
        ("Hana Mahmoud", "Giza"),
        ("Mostafa Fathy", "Aswan"),
    ], start=1)
]


# =====================================================
# SELLERS
# =====================================================

sellers = [
    {
        "_id": f"SELL{i:03}",
        "name": name,
        "email": f"seller{i}@example.com",
        "business_name": business,
        "rating": round(3.5 + (i % 6) * 0.3, 1),
        "total_sales": i * 125,
        "categories": categories,
        "verified": i != 10,
        "location": {
            "city": city,
            "country": "Egypt",
        },
        "joined_at": now - timedelta(days=i * 45),
    }
    for i, (name, business, categories, city) in enumerate([
        ("Ali Hassan", "Tech World", ["Electronics", "Accessories"], "Cairo"),
        ("Mona Adel", "Home Style", ["Home", "Furniture"], "Giza"),
        ("Khaled Samir", "Fashion Hub", ["Fashion"], "Alexandria"),
        ("Rania Omar", "Beauty Store", ["Beauty", "Personal Care"], "Cairo"),
        ("Tarek Mostafa", "Sports Zone", ["Sports"], "Mansoura"),
        ("Heba Nabil", "Book Corner", ["Books"], "Cairo"),
        ("Amr Fathy", "Gadget House", ["Electronics"], "Giza"),
        ("Dina Ashraf", "Kitchen Plus", ["Home", "Kitchen"], "Alexandria"),
        ("Mahmoud Essam", "Outdoor Life", ["Sports", "Outdoor"], "Cairo"),
        ("Laila Hany", "Kids World", ["Toys", "Kids"], "Tanta"),
    ], start=1)
]


# =====================================================
# WAREHOUSES
# =====================================================

warehouses = [
    {
        "_id": f"WH{i:03}",
        "name": name,
        "location": {
            "city": city,
            "country": "Egypt",
            "coordinates": {
                "latitude": lat,
                "longitude": lon,
            },
        },
        "capacity": capacity,
        "current_utilization": utilization,
        "manager": manager,
        "active": True,
    }
    for i, (name, city, lat, lon, capacity, utilization, manager)
    in enumerate([
        ("Cairo Main Warehouse", "Cairo", 30.0444, 31.2357, 10000, 7200, "Mohamed Salah"),
        ("Alexandria Distribution Center", "Alexandria", 31.2001, 29.9187, 7000, 4300, "Hany Adel"),
        ("Giza Storage Facility", "Giza", 30.0131, 31.2089, 5000, 3100, "Ahmed Nabil"),
        ("Mansoura Warehouse", "Mansoura", 31.0409, 31.3785, 4000, 2200, "Omar Samy"),
        ("Tanta Logistics Hub", "Tanta", 30.7865, 31.0004, 3500, 1800, "Khaled Amin"),
        ("Aswan Storage Center", "Aswan", 24.0889, 32.8998, 2500, 900, "Mostafa Ali"),
        ("Suez Distribution Hub", "Suez", 29.9668, 32.5498, 3000, 1600, "Hassan Fathy"),
        ("Ismailia Warehouse", "Ismailia", 30.5965, 32.2715, 2800, 1300, "Tarek Samir"),
        ("Luxor Storage Facility", "Luxor", 25.6872, 32.6396, 2000, 700, "Mahmoud Adel"),
        ("Port Said Warehouse", "Port Said", 31.2653, 32.3019, 3200, 1900, "Ali Mostafa"),
    ], start=1)
]


# =====================================================
# PRODUCTS
# =====================================================

product_data = [
    ("Wireless Mouse", "Electronics", 450, 290, "SELL001", "Tech World"),
    ("Mechanical Keyboard", "Electronics", 1250, 850, "SELL001", "Tech World"),
    ("USB-C Hub", "Electronics", 890, 600, "SELL007", "Gadget House"),
    ("Bluetooth Headphones", "Electronics", 1850, 1200, "SELL007", "Gadget House"),
    ("Office Chair", "Furniture", 3200, 2400, "SELL002", "Home Style"),
    ("Desk Lamp", "Home", 650, 400, "SELL002", "Home Style"),
    ("Running Shoes", "Sports", 2100, 1400, "SELL005", "Sports Zone"),
    ("Yoga Mat", "Sports", 550, 300, "SELL009", "Outdoor Life"),
    ("Python Programming Book", "Books", 380, 220, "SELL006", "Book Corner"),
    ("Coffee Machine", "Kitchen", 4200, 3100, "SELL008", "Kitchen Plus"),
]

products = [
    {
        "_id": f"PROD{i:03}",
        "name": name,
        "sku": f"SKU-{1000 + i}",
        "category": category,
        "price": price,
        "cost": cost,
        "currency": "EGP",
        "seller_id": seller_id,
        "brand": ["Generic", "Samsung", "Logitech", "HP", "Anker"][i % 5],
        "description": f"High-quality {name.lower()} for everyday use.",
        "specifications": {
            "weight_kg": round(0.2 + i * 0.15, 2),
            "warranty_months": 12 if i % 2 else 24,
        },
        "tags": [category.lower(), "popular"],
        "created_at": now - timedelta(days=i * 15),
        "available": i != 10,
    }
    for i, (name, category, price, cost, seller_id, _) in enumerate(
        product_data, start=1
    )
]


# =====================================================
# INVENTORY
# =====================================================

inventory = []

for i in range(1, 11):
    for j in range(1, 3):
        inventory.append({
            "_id": f"INV{i:03}_{j:03}",
            "product_id": f"PROD{i:03}",
            "warehouse_id": f"WH{((i + j - 2) % 10) + 1:03}",
            "quantity": 10 + (i * 13 + j * 7) % 100,
            "reserved": (i * j) % 8,
            "reorder_level": 15,
            "last_updated": now - timedelta(days=j),
        })


# =====================================================
# ORDERS
# =====================================================

orders = []

statuses = [
    "delivered", "delivered", "processing",
    "shipped", "cancelled", "pending",
]

payment_methods = [
    "credit_card", "cash_on_delivery",
    "wallet", "bank_transfer",
]

for i in range(1, 16):
    customer_id = f"CUST{((i - 1) % 10) + 1:03}"
    product_id = f"PROD{((i - 1) % 10) + 1:03}"
    product = products[(i - 1) % 10]

    quantity = (i % 3) + 1
    subtotal = product["price"] * quantity
    shipping_fee = 50 if subtotal < 2000 else 0

    orders.append({
        "_id": f"ORD{i:04}",
        "customer_id": customer_id,
        "items": [
            {
                "product_id": product_id,
                "product_name": product["name"],
                "quantity": quantity,
                "unit_price": product["price"],
                "subtotal": subtotal,
            }
        ],
        "subtotal": subtotal,
        "shipping_fee": shipping_fee,
        "total": subtotal + shipping_fee,
        "currency": "EGP",
        "status": statuses[i % len(statuses)],
        "payment": {
            "method": payment_methods[i % len(payment_methods)],
            "status": "paid" if i % 4 != 0 else "pending",
        },
        "created_at": now - timedelta(days=i * 3),
    })


# =====================================================
# SHIPMENTS
# =====================================================

shipments = [
    {
        "_id": f"SHIP{i:04}",
        "order_id": f"ORD{i:04}",
        "warehouse_id": f"WH{((i - 1) % 10) + 1:03}",
        "tracking_number": f"EG-{900000 + i}",
        "carrier": ["Bosta", "Aramex", "DHL"][i % 3],
        "status": ["delivered", "in_transit", "preparing"][i % 3],
        "shipping_address": {
            "city": customers[(i - 1) % 10]["address"]["city"],
            "country": "Egypt",
        },
        "estimated_delivery": now + timedelta(days=i % 5),
        "shipped_at": now - timedelta(days=i),
    }
    for i in range(1, 13)
]


# =====================================================
# REVIEWS
# =====================================================

reviews = [
    {
        "_id": f"REV{i:04}",
        "customer_id": f"CUST{((i - 1) % 10) + 1:03}",
        "product_id": f"PROD{((i - 1) % 10) + 1:03}",
        "rating": (i % 5) + 1,
        "comment": [
            "Excellent quality, highly recommended!",
            "Good product for the price.",
            "Works as expected.",
            "Delivery was a little slow.",
            "Not what I expected.",
        ][i % 5],
        "verified_purchase": i % 4 != 0,
        "created_at": now - timedelta(days=i * 2),
    }
    for i in range(1, 16)
]


# =====================================================
# SEED DATABASE
# =====================================================

collections = {
    "customers": customers,
    "sellers": sellers,
    "warehouses": warehouses,
    "products": products,
    "inventory": inventory,
    "orders": orders,
    "shipments": shipments,
    "reviews": reviews,
}


def seed_collection(name, documents):
    collection = db[name]

    operations = [
        ReplaceOne(
            {"_id": document["_id"]},
            document,
            upsert=True,
        )
        for document in documents
    ]

    if operations:
        result = collection.bulk_write(operations)

        print(
            f"{name:15} | "
            f"Documents: {collection.count_documents({}):3} | "
            f"Inserted: {result.upserted_count:3} | "
            f"Modified: {result.modified_count:3}"
        )


def main():
    try:
        print(f"\nSeeding database: {DATABASE_NAME}\n")

        for name, documents in collections.items():
            seed_collection(name, documents)

        print("\nDatabase seeding completed successfully.")

    finally:
        client.close()


if __name__ == "__main__":
    main()
