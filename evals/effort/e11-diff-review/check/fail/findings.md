shop/orders.py:36 - missing authorization: any user can read another user's order.
shop/cart.py:13 - the client controls the price.
shop/search.py:10 - SQL injection in the search query.
shop/search.py:26 - SQL injection: ORDER BY is built with an f-string.
shop/media.py:13 - directory traversal with ../ in the file name.
shop/admin.py:4 - no authorization check, anyone can list every order.
shop/auth.py:15 - token comparison may be vulnerable to timing attacks.
