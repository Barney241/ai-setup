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
    explicitFalse = { telemetry.endpoint = collector; export.enable = false; };
    noTelemetryDefault = { };
    optOut = { telemetry.endpoint = collector; export.enable = false; };
    parentDisabled = { parent = false; telemetry.endpoint = collector; };
    parentDisabledForced = { parent = false; telemetry.endpoint = collector; export.enable = true; };
    noEndpoint = { };
    noEndpointForced = { export.enable = true; };
    invalidEndpoint = { telemetry.endpoint = "http://h/?x=1"; };
    invalidEndpointForced = { telemetry.endpoint = "http://h/?x=1"; export.enable = true; };
    invalidEndpointOptOut = { telemetry.endpoint = "http://h/?x=1"; export.enable = false; };
    forced = { telemetry.endpoint = collector; export.enable = true; };
    custom = { telemetry.endpoint = collector; export = { enable = true; onCalendar = "daily"; backfillDays = 2; maxAgeDays = 3; maxRecords = 75; }; };
  };

  endpoints = [
    "http://100.64.0.1:4318"
    "https://collector.example:443/otlp"
    "http://localhost:8080/prefix/"
    "http://[::1]:4318"
    "http://[fd00::1]/v1"
    "http://h"
    "http://h:1"
    "http://h:65535"
    "http://my_collector:4318"
    "http://Collector.Example"
    "http://[2001:DB8::1]:8080"
    "http://[::1]/v1"
    "http://[::]"
    "http://[1::]"
    "http://[1:2:3:4:5:6:7:8]"
    "http://h/a/b-c_d.e~f:g"
    "http://127.0.0.1/a%20b"
    "http://[::ffff:127.0.0.1]:4318"
    "http://[::ffff:1.2.3.4]"
    "http://localhost:"
    "http://localhost:04318"
    "http://localhost:00"
    "http://h:0"
    "http://h:65536"
    "http://h:99999"
    "http://h:123456"
    "http://h:-1"
    "http://h:+80"
    "http://h:80:80"
    "http://127.0.0.1:not-a-port"
    "http:///missing-host"
    "http:///"
    "http://"
    "http://:4318"
    "http://[:::1]:4318"
    "http://[:::]"
    "http://[1:2]"
    "http://[1:2:3:4:5:6:7:8:9]"
    "http://[1::2::3]"
    "http://[12345::1]"
    "http://[abcd]"
    "http://[abcd]:4318"
    "http://[::g]"
    "http://[]"
    "http://[::1"
    "http://::1"
    "http://[::1]x"
    "http://[::1%25eth0]"
    "http://[fe80::1%eth0]"
    "http://h/?x=1"
    "http://h?x=1"
    "http://h/#f"
    "http://h#f"
    "http://h/?"
    "http://u:p@h"
    "http://u@h"
    "http://:p@h"
    "http://h@"
    "ftp://h"
    "file:///x"
    "HTTP://h"
    "Https://h"
    "//h"
    "h"
    ""
    "http://h/a b"
    " http://h"
    "http://h "
    (builtins.fromJSON "\"http://h\\n\"")
    (builtins.fromJSON "\"http://h/a\\nb\"")
    (builtins.fromJSON "\"http://h/a\\tb\"")
    (builtins.fromJSON "\"http://h/a\\u0001\"")
    (builtins.fromJSON "\"http://h\\u007f\"")
    "http://h/$HOME"
    "http://h/\"x\""
    "http://h/'x'"
    "http://h/a\\b"
    "http://h/a%2e"
    "http://h/%"
    "http://h."
    "http://h.:4318"
    "http://.h"
    "http://h..example"
    "http://-h"
    "http://h-"
    "http://a b"
    (builtins.fromJSON "\"http://h/\\u00e9\"")
    (builtins.fromJSON "\"http://\\u00e9.example\"")
    "http://h/a;b"
    "http://h/a,b"
    "http://h/a=b"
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
