{ python3, runCommand, writeShellApplication }:

let
  python = python3.withPackages (packages: [ packages.pillow ]);
in
{
  shots = writeShellApplication {
    name = "ai-setup-shots";
    text = ''exec ${python}/bin/python3 ${../bin/ai-setup-shots.py} "$@"'';
  };

  tests = runCommand "ai-setup-shots-tests" { nativeBuildInputs = [ python ]; } ''
    mkdir -p work/bin work/tests
    cp ${../bin/ai-setup-shots.py} work/bin/ai-setup-shots.py
    cp ${../tests/test_shots.py} work/tests/test_shots.py
    cp -r ${../tests/shots_pillow} work/tests/shots_pillow
    cd work
    python3 -m unittest discover -s tests -v
    python3 -m unittest discover -s tests/shots_pillow -v
    touch $out
  '';
}
