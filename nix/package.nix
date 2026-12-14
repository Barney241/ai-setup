{ lib, writeShellApplication, symlinkJoin, makeWrapper, git, openssh, coreutils, gnugrep, gnused, jq, curl, python3, environmentDefaults ? { } }:

let
  script = lib.removePrefix "#!/usr/bin/env -S bash -p\n" (builtins.readFile ../bin/ai-setup);

  commands = writeShellApplication {
    name = "ai-setup";
    runtimeInputs = [ git openssh coreutils gnugrep gnused jq curl ];
    text = script;
  };

  configuredCommands = symlinkJoin {
    name = "ai-setup";
    paths = [ commands ];
    nativeBuildInputs = [ makeWrapper ];
    postBuild = ''
      wrapProgram $out/bin/ai-setup ${lib.concatStringsSep " " (lib.mapAttrsToList (name: value: "--set-default ${name} ${lib.escapeShellArg value}") environmentDefaults)}
    '';
  };

  otherCommands = if environmentDefaults == { } then commands else configuredCommands;

  ciDefaults = lib.concatStrings (lib.mapAttrsToList (name: value: ''
    [ -n "''${${name}+set}" ] || export ${name}=${lib.escapeShellArg value}
  '') environmentDefaults);

  entryScript = lib.replaceStrings
    [ "/usr/bin/env -i --" ''("$BASH" "$0")'' ]
    [ "${coreutils}/bin/env -i --" "(${otherCommands}/bin/ai-setup)" ]
    script;
in
(writeShellApplication {
  name = "ai-setup";
  text = ''
    AI_SETUP_CI_PYTHON=${lib.escapeShellArg "${python3}/bin/python3"}
    AI_SETUP_CI_SCRIPT=''${AI_SETUP_CI_SCRIPT:-${lib.escapeShellArg "${../bin/ai-setup-ci.py}"}}
  '' + ciDefaults + entryScript;
}).overrideAttrs (previous: {
  buildCommand = previous.buildCommand + ''
    sed -i '1s/$/ -p/' "$out/bin/ai-setup"
  '';
})
