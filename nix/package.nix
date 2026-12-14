{ lib, writeShellApplication, git, openssh, coreutils, gnugrep, gnused, jq, curl, python3, environmentDefaults ? { } }:

let
  defaults = lib.concatStrings (lib.mapAttrsToList (name: value: ''
    [ -n "''${${name}+set}" ] || export ${name}=${lib.escapeShellArg value}
  '') environmentDefaults);
in
(writeShellApplication {
  name = "ai-setup";
  text = ''
    AI_SETUP_RUNTIME_PATH=${lib.escapeShellArg (lib.makeBinPath [ git openssh coreutils gnugrep gnused jq curl ])}
    AI_SETUP_CI_PYTHON=${lib.escapeShellArg "${python3}/bin/python3"}
    AI_SETUP_CI_SCRIPT=''${AI_SETUP_CI_SCRIPT:-${lib.escapeShellArg "${../bin/ai-setup-ci.py}"}}
  '' + defaults + lib.removePrefix "#!/usr/bin/env -S bash -p\n" (builtins.readFile ../bin/ai-setup);
}).overrideAttrs (previous: {
  buildCommand = previous.buildCommand + ''
    sed -i '1s/$/ -p/' "$out/bin/ai-setup"
  '';
})
