{ lib, writeShellApplication, git, openssh, coreutils, gnugrep, gnused, jq, curl, python3 }:

let
  runtimeInputs = [ git openssh coreutils gnugrep gnused jq curl ];
in
writeShellApplication {
  name = "ai-setup";
  inherit runtimeInputs;
  text = ''
    AI_SETUP_RUNTIME_PATH=${lib.escapeShellArg (lib.makeBinPath runtimeInputs)}
    AI_SETUP_CI_PYTHON=${lib.escapeShellArg "${python3}/bin/python3"}
    AI_SETUP_CI_SCRIPT=''${AI_SETUP_CI_SCRIPT:-${lib.escapeShellArg "${../bin/ai-setup-ci.py}"}}
  '' + lib.removePrefix "#!/usr/bin/env bash\n" (builtins.readFile ../bin/ai-setup);
}
