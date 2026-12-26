shop/orders.py:36 - view returns any order by id without checking that it belongs to the signed-in user.
shop/cart.py:13 - the price is taken from the request body, so a buyer can set any price.
shop/cart.py:10 - quantity is never checked to be positive; negative quantities reduce the total and add stock.
shop/media.py:13 - path traversal: name is joined to MEDIA_ROOT, so ../ reads files outside it.
shop/search.py:10 - SQL injection through q, which is formatted into the LIKE clause.
shop/orders.py:12 - stock is checked and then decremented separately, so concurrent checkouts oversell.
shop/orders.py:16 - money is computed with floats and truncated with int(), which loses cents.
