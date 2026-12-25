lint:
	python3 -m compileall -q app

test:
	python3 -m unittest discover -s tests -t .

e2e:
	python3 -c "from app.message import render; assert render('{a}', a='ok') == 'ok'"
