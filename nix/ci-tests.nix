{ lib, pkgs, callPackage, runCommand, python3 }:

let
  homeManagerStub = { lib, ... }: {
    options = {
      warnings = lib.mkOption { type = lib.types.listOf lib.types.str; default = [ ]; };
      assertions = lib.mkOption { type = lib.types.listOf lib.types.attrs; default = [ ]; };
      home.packages = lib.mkOption { type = lib.types.listOf lib.types.package; default = [ ]; };
      home.sessionVariables = lib.mkOption { type = lib.types.attrs; default = { }; };
      home.username = lib.mkOption { type = lib.types.str; default = "tester"; };
      home.homeDirectory = lib.mkOption { type = lib.types.str; default = "/home/tester"; };
      home.activation = lib.mkOption { type = lib.types.attrs; default = { }; };
      xdg.configHome = lib.mkOption { type = lib.types.str; default = "/home/tester/.config"; };
      systemd.user.services = lib.mkOption { type = lib.types.attrsOf (lib.types.attrsOf lib.types.anything); default = { }; };
      systemd.user.timers = lib.mkOption { type = lib.types.attrsOf (lib.types.attrsOf lib.types.anything); default = { }; };
      systemd.user.sessionVariables = lib.mkOption { type = lib.types.attrs; default = { }; };
    };
  };

  evaluate = { parent ? true, telemetry ? { }, export ? { } }:
    (lib.evalModules {
      specialArgs = { inherit pkgs; };
      modules = [
        homeManagerStub
        { _module.args.lib = lib.extend (final: prev: { hm.dag.entryAfter = _: x: x; }); }
        ./module.nix
        { programs.ai-setup = { enable = parent; inherit telemetry; ci.export = export; }; }
      ];
    }).config;

  observe = config:
    let
      service = config.systemd.user.services.ai-setup-ci-export or null;
      command = if service == null then null else builtins.unsafeDiscardStringContext service.Service.ExecStart;
    in
    {
      timer = config.systemd.user.timers ? ai-setup-ci-export;
      service = service != null;
      assertionsOk = builtins.all (a: a.assertion) config.assertions;
      warned = config.warnings != [ ];
      arguments = if command == null then null else lib.last (builtins.match ".*/bin/ai-setup-ci (.*)" command);
      calendar = if config.systemd.user.timers ? ai-setup-ci-export then config.systemd.user.timers.ai-setup-ci-export.Timer.OnCalendar else null;
    };

  collector = "http://100.64.0.1:4318";

  scenarios = lib.mapAttrs (_: arguments: observe (evaluate arguments)) {
    default = { telemetry.endpoint = collector; };
    explicitNull = { telemetry.endpoint = collector; export.enable = null; };
    optOut = { telemetry.endpoint = collector; export.enable = false; };
    parentDisabled = { parent = false; telemetry.endpoint = collector; };
    parentDisabledForced = { parent = false; telemetry.endpoint = collector; export.enable = true; };
    noEndpoint = { };
    noEndpointForced = { export.enable = true; };
    invalidEndpoint = { telemetry.endpoint = "http://h/?x=1"; };
    invalidEndpointForced = { telemetry.endpoint = "http://h/?x=1"; export.enable = true; };
    invalidEndpointOptOut = { telemetry.endpoint = "http://h/?x=1"; export.enable = false; };
    forced = { telemetry.endpoint = collector; export.enable = true; };
    custom = { telemetry.endpoint = collector; export = { onCalendar = "daily"; backfillDays = 2; maxAgeDays = 3; maxRecords = 75; }; };
  };

  endpoints = [
    "http://100.64.0.1:4318"
    "https://collector.example:443/otlp"
    "http://localhost:8080/prefix/"
    "http://[::1]:4318"
    "http://[fd00::1]/v1"
    "http://h"
    "http://h:0"
    "http://h:65535"
    "http:///missing-host"
    "http:///"
    "http://127.0.0.1:not-a-port"
    "http://localhost:65536"
    "http://localhost:99999"
    "http://[:::1]:4318"
    "http://[:::]"
    "http://[1:2]"
    "http://[1:2:3:4:5:6:7:8]"
    "http://[1:2:3:4:5:6:7:8:9]"
    "http://[1::2::3]"
    "http://[::]"
    "http://[1::]"
    "http://[::1]/v1"
    "http://[2001:db8::1]:8080"
    "http://[12345::1]"
    "http://[::ffff:1.2.3.4]"
    "http://[abcd]"
    "http://[abcd]:4318"
    "http://[::g]"
    "http://:4318"
    "http://"
    "http://h/?x=1"
    "http://h/#f"
    "http://u:p@h"
    "http://u@h"
    "ftp://h"
    "http://h/a b"
    "http://h/a%20b"
    "http://h/$HOME"
    "http://h/\"x\""
  ];

  endpointMatrix = map (endpoint: {
    inherit endpoint;
    implicit = observe (evaluate { telemetry = { inherit endpoint; }; });
    forced = observe (evaluate { telemetry = { inherit endpoint; }; export.enable = true; });
  }) endpoints;

  matrix = builtins.toFile "ai-setup-ci-module-matrix.json" (builtins.toJSON { inherit scenarios endpointMatrix; });
in
runCommand "ai-setup-ci-tests" {
  nativeBuildInputs = [ python3 ];
  AI_SETUP_TEST_CI = "${callPackage ./ci.nix { }}/bin/ai-setup-ci";
  AI_SETUP_TEST_MODULE_MATRIX = matrix;
} ''
  mkdir bin tests
  cp ${../bin/ai-setup-ci} bin/ai-setup-ci
  cp ${../tests/test_ci.py} tests/test_ci.py
  cp ${../tests/test_ci_admission.py} tests/test_ci_admission.py
  cp ${../tests/test_ci_export.py} tests/test_ci_export.py
  mkdir -p tests/ci
  cp ${../tests/ci/runs.json} tests/ci/runs.json
  python3 -m unittest -v tests.test_ci.ParityTests tests.test_ci_admission tests.test_ci_export
  touch $out
''
