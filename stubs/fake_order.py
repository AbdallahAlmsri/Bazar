"""Fake order service (port 8082) for testing the front-end alone.
It follows the API contract but has no database and does not talk to the catalog."""
from flask import Flask, jsonify

app = Flask(__name__)


@app.route("/purchase/<int:item_id>", methods=["PUT", "POST"])
def purchase(item_id):
    if item_id == 99:
        return jsonify({"success": False, "message": "no book with id 99"}), 404
    if item_id == 4:
        return jsonify({"success": False, "message": "out of stock"}), 409
    return jsonify({"success": True, "message": f"bought book fake-{item_id}",
                    "order_id": 1, "book_id": item_id})


@app.get("/orders")
def orders():
    return jsonify([])


if __name__ == "__main__":
    app.run(port=8082)