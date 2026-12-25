"""Why does the shop not show the blue lamp? Three separate reasons."""

from dataclasses import dataclass

import whygone


@dataclass
class Product:
    name: str
    price: float
    stock: int
    tags: list[str]


def is_sellable(product: Product) -> bool:
    return product.stock > 0 and product.price > 0


def search(products: list[Product], word: str, limit: int = 3) -> list[str]:
    found = [p for p in products if word in p.name.lower()]
    sellable = [p for p in found if is_sellable(p)]
    kept = []
    for product in sellable:
        if "hidden" in product.tags:
            continue
        kept.append(product)
    kept.sort(key=lambda p: p.price)
    return [p.name for p in kept[:limit]]


PRODUCTS = [
    Product("Red lamp", 10, 4, []),
    Product("Green lamp", 12, 1, []),
    Product("Desk lamp", 15, 9, []),
    Product("Blue lamp", 40, 0, ["hidden"]),
    Product("Chair", 30, 2, []),
]

if __name__ == "__main__":
    print(whygone.why_missing(whygone.match(name="Blue lamp"), search, PRODUCTS, "lamp"))
