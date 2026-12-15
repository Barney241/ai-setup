{ runCommand, python3 }:

runCommand "ai-setup-ci" { meta.mainProgram = "ai-setup-ci"; } ''
  mkdir -p $out/bin
  { echo '#!${python3}/bin/python3 -IS'; tail -n +2 ${../bin/ai-setup-ci}; } > $out/bin/ai-setup-ci
  chmod +x $out/bin/ai-setup-ci
''
