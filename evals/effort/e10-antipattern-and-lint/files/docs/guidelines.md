# Code guidelines

## 1. Never swallow errors
A handler for everything (bare `except`, `Exception` or `BaseException`, alone or inside a tuple)
must re-raise or log the failure with the module `logger`. A handler of any kind whose body does
nothing (`pass`, `...`, `continue`) swallows too, as does any other construct that silently
discards a broad exception. Catching a specific exception and returning a fallback is fine.

## 2. No mutable default arguments
No list, dict or set as a parameter default, however it is written. Use `None` or an immutable value.

## 3. Only `services/config.py` reads the environment
No other module reads environment variables, however `os` is imported.

## 4. No `print` in services
Use the module `logger`. Command line programs under `tools/` print their output and that is fine.
