{ config, lib, pkgs, ... }:

let
  cfg = config.programs.ai-setup;

  aiSetupScript = pkgs.callPackage ./package.nix { };

  playwrightChromium = pkgs.runCommand "playwright-chromium" { } ''
    ln -s ${pkgs.playwright-driver.browsers}/chromium-*/chrome-linux64/chrome $out
  '';

  aiSetupEnv = {
    AI_SETUP_DIR = cfg.checkout;
    AI_SETUP_REPO = cfg.repo;
    AI_SETUP_BRANCH = cfg.branch;
    AI_SETUP_FLEET = lib.concatStringsSep " " cfg.fleet;
    AI_SETUP_TELEMETRY_ENDPOINT = lib.optionalString (cfg.telemetry.endpoint != null) cfg.telemetry.endpoint;
    AI_SETUP_TELEMETRY_QUERY_URL = lib.optionalString (cfg.telemetry.queryUrl != null) cfg.telemetry.queryUrl;
    AI_SETUP_TELEMETRY_CONTENT = lib.boolToString cfg.telemetry.content;
    AI_SETUP_HUB_URL = lib.optionalString (cfg.hub.url != null) cfg.hub.url;
    AI_SETUP_HUB_KEY_FILE = cfg.hub.observerKeyFile;
  };

  playwrightEnv = lib.optionalAttrs cfg.playwright.enable {
    PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH = "${playwrightChromium}";
  };

  aiSetupCi = pkgs.callPackage ./ci.nix { };

  aiSetup = pkgs.symlinkJoin {
    name = "ai-setup";
    paths = [ aiSetupScript ];
    nativeBuildInputs = [ pkgs.makeWrapper ];
    postBuild = ''
      wrapProgram $out/bin/ai-setup ${lib.concatStringsSep " " (lib.mapAttrsToList (name: value: "--set-default ${name} ${lib.escapeShellArg value}") (aiSetupEnv // playwrightEnv))}
    '';
  };

  toolchain = with pkgs; [ gh git jq python3 ripgrep (pkgs.callPackage ./shots.nix { }).shots ];

  playwrightTools = with pkgs; [ playwright-test playwright-mcp ];

  endpointPort = "(:([1-9][0-9]{0,3}|[1-5][0-9]{4}|6[0-4][0-9]{3}|65[0-4][0-9]{2}|655[0-2][0-9]|6553[0-5]))?";

  hextet = "[0-9A-Fa-f]{1,4}";

  ipv6Literal = lib.concatStringsSep "|" [
    "(${hextet}:){7}${hextet}"
    "(${hextet}:){1,7}:"
    "(${hextet}:){1,6}:${hextet}"
    "(${hextet}:){1,5}(:${hextet}){1,2}"
    "(${hextet}:){1,4}(:${hextet}){1,3}"
    "(${hextet}:){1,3}(:${hextet}){1,4}"
    "(${hextet}:){1,2}(:${hextet}){1,5}"
    "${hextet}:(:${hextet}){1,6}"
    ":((:${hextet}){1,7}|:)"
  ];

  dnsLabel = "[A-Za-z0-9]([A-Za-z0-9_-]*[A-Za-z0-9])?";

  endpointHost = "(${dnsLabel}([.]${dnsLabel})*|[[](${ipv6Literal})[]])";

  exportEndpointPattern = endpoint: builtins.match "https?://${endpointHost}${endpointPort}(/[A-Za-z0-9._~:/-]*)?" endpoint != null;

  exportEndpointUsable = cfg.telemetry.endpoint != null && exportEndpointPattern cfg.telemetry.endpoint;

  exportEnabled = if cfg.ci.export.enable == null then exportEndpointUsable else cfg.ci.export.enable;

  servicePath = lib.concatStringsSep ":" [
    (lib.makeBinPath ([ aiSetup aiSetupCi ] ++ toolchain ++ playwrightTools))
    "/etc/profiles/per-user/${config.home.username}/bin"
    "/run/current-system/sw/bin"
  ];
in
{
  options.programs.ai-setup = {
    enable = lib.mkEnableOption "the ai-setup agent skills, kept in sync across the fleet";

    checkout = lib.mkOption {
      type = lib.types.str;
      default = "${config.home.homeDirectory}/Projects/personal/ai-setup";
      description = "Live git checkout that skills are linked from. Edit skills here.";
    };

    repo = lib.mkOption {
      type = lib.types.str;
      default = "https://github.com/Barney241/ai-setup.git";
      description = "Remote the checkout is cloned from and pushed to.";
    };

    branch = lib.mkOption {
      type = lib.types.str;
      default = "main";
      description = "Branch to track.";
    };

    fleet = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      example = [ "desktop" "laptop" "server" ];
      description = "SSH hosts that `ai-setup push` and `ai-setup fleet` sync immediately.";
    };

    interval = lib.mkOption {
      type = lib.types.str;
      default = "15min";
      description = "How often every host fast-forwards its checkout.";
    };

    playwright.enable = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Install the Playwright CLI and MCP server with a Nix Chromium that runs on NixOS.";
    };

    telemetry = {
      endpoint = lib.mkOption {
        type = lib.types.nullOr lib.types.str;
        default = null;
        example = "http://100.64.0.1:4318";
        description = "OTLP/HTTP base URL. `ai-setup sync` points Claude Code and Codex at it. Null turns export off.";
      };

      queryUrl = lib.mkOption {
        type = lib.types.nullOr lib.types.str;
        default = null;
        example = "http://100.64.0.1:8123";
        description = "ClickHouse HTTP URL behind `ai-setup query`, `ai-setup report` and the telemetry MCP server.";
      };

      content = lib.mkOption {
        type = lib.types.bool;
        default = false;
        description = "Also export prompts, responses and tool input and output. They can contain secrets and client code.";
      };
    };

    ci.export = {
      enable = lib.mkOption {
        type = lib.types.nullOr lib.types.bool;
        default = null;
        defaultText = lib.literalMD "on when `telemetry.endpoint` is a usable http(s) URL, otherwise off";
        description = "Every 15 minutes send new local CI run records (`ai-setup-ci run`) to `telemetry.endpoint`, the one private collector, and nothing else. Null (default) follows the fleet telemetry: on when `telemetry.endpoint` is a usable URL, off when it is null or unusable. false turns it off. true forces it on and then needs a usable `telemetry.endpoint`. Only runs recorded after the first run are sent. See docs/ci-export.md.";
      };

      onCalendar = lib.mkOption {
        type = lib.types.str;
        default = "*:0/15";
        description = "When to export, as a systemd calendar expression.";
      };

      backfillDays = lib.mkOption {
        type = lib.types.ints.between 0 14;
        default = 0;
        description = "Applied once, on the first run. 0 sends only runs recorded after the first run. A number up to 14 also sends the runs of that many days back. Ignored after the first run.";
      };

      maxAgeDays = lib.mkOption {
        type = lib.types.ints.between 1 14;
        default = 14;
        description = "Runs older than this are never sent automatically.";
      };

      maxRecords = lib.mkOption {
        type = lib.types.ints.between 1 2000;
        default = 2000;
        description = "Most unsent runs sent per run of the unit, newest first. The rest wait for the next run.";
      };
    };

    reviewPoll = {
      enable = lib.mkOption {
        type = lib.types.bool;
        default = false;
        description = "Poll GitHub on weekdays and trigger the review-inbox webhook task when a PR waiting on you is new or changed. Turn on for one host only: the one whose T3 owns the task.";
      };

      webhookUrlFile = lib.mkOption {
        type = lib.types.str;
        default = "${config.xdg.configHome}/ai-setup/review-inbox-webhook";
        defaultText = lib.literalExpression ''"''${config.xdg.configHome}/ai-setup/review-inbox-webhook"'';
        description = "File holding the T3 webhook URL of the review-inbox task. The poller does nothing until it exists.";
      };

      onCalendar = lib.mkOption {
        type = lib.types.str;
        default = "Mon..Fri 08..18:00/3:00";
        description = "When to poll, as a systemd calendar expression.";
      };
    };

    hub = {
      url = lib.mkOption {
        type = lib.types.nullOr lib.types.str;
        default = null;
        example = "https://server.example-tailnet.ts.net:8317";
        description = "Base URL of CLIProxy Hub. Turns on the `ai-setup hub` CLI. No MCP server is registered. Null leaves it off.";
      };

      observerKeyFile = lib.mkOption {
        type = lib.types.str;
        default = "${config.xdg.configHome}/ai-setup/hub-observer-key";
        defaultText = lib.literalExpression ''"''${config.xdg.configHome}/ai-setup/hub-observer-key"'';
        description = "File holding the hub's read-only observer key. Never the management key.";
      };
    };
  };

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = cfg.ci.export.enable != true || cfg.telemetry.endpoint != null;
        message = "programs.ai-setup.ci.export.enable needs programs.ai-setup.telemetry.endpoint.";
      }
      {
        assertion = cfg.ci.export.enable != true || cfg.telemetry.endpoint == null || exportEndpointPattern cfg.telemetry.endpoint;
        message = "programs.ai-setup.telemetry.endpoint must be a plain http(s) base URL with a host and an optional port from 1 to 65535 without leading zeros (letters, digits and . _ ~ : / - in the path; no query, fragment, credentials, spaces, quotes, % or $) to be used by programs.ai-setup.ci.export.";
      }
    ];

    warnings = lib.optional (cfg.ci.export.enable == null && cfg.telemetry.endpoint != null && !exportEndpointUsable)
      "programs.ai-setup.telemetry.endpoint is not a plain http(s) base URL, so local CI records are not exported; fix it or set programs.ai-setup.ci.export.enable explicitly.";

    home.packages = [ aiSetup aiSetupCi ] ++ toolchain ++ lib.optionals cfg.playwright.enable playwrightTools;

    home.sessionVariables = aiSetupEnv // playwrightEnv;

    systemd.user.sessionVariables = aiSetupEnv // playwrightEnv;

    systemd.user.services.ai-setup-sync = {
      Unit.Description = "Fast-forward the ai-setup checkout and relink agent skills";
      Service = {
        Type = "oneshot";
        ExecStart = "${aiSetup}/bin/ai-setup sync";
        Environment = lib.mapAttrsToList (name: value: "${name}=${value}") (aiSetupEnv // playwrightEnv // { PATH = servicePath; });
      };
    };

    systemd.user.timers.ai-setup-sync = {
      Unit.Description = "Keep the ai-setup checkout in sync";
      Timer = {
        OnStartupSec = "1min";
        OnUnitActiveSec = cfg.interval;
        RandomizedDelaySec = "1min";
      };
      Install.WantedBy = [ "timers.target" ];
    };

    systemd.user.services.ai-setup-review-poll = lib.mkIf cfg.reviewPoll.enable {
      Unit = {
        Description = "Trigger review-inbox when a PR waiting on me is new or changed";
        ConditionPathExists = cfg.reviewPoll.webhookUrlFile;
      };
      Service = {
        Type = "oneshot";
        ExecStart = "${pkgs.python3}/bin/python3 ${cfg.checkout}/skills/review-inbox/scripts/review-poll --webhook-file ${lib.escapeShellArg cfg.reviewPoll.webhookUrlFile}";
        Environment = [ "PATH=${servicePath}" ];
      };
    };

    systemd.user.timers.ai-setup-review-poll = lib.mkIf cfg.reviewPoll.enable {
      Unit.Description = "Poll for PRs waiting on my review";
      Timer.OnCalendar = cfg.reviewPoll.onCalendar;
      Install.WantedBy = [ "timers.target" ];
    };

    systemd.user.services.ai-setup-stack-reaper = {
      Unit.Description = "Stop idle ai-setup stacks and drop dead leases";
      Service = {
        Type = "oneshot";
        ExecStart = "${aiSetup}/bin/ai-setup stack reap";
        Environment = [ "PATH=${servicePath}" ];
      };
    };

    systemd.user.timers.ai-setup-stack-reaper = {
      Unit.Description = "Reap idle ai-setup stacks";
      Timer = {
        OnBootSec = "2min";
        OnUnitActiveSec = "5min";
      };
      Install.WantedBy = [ "timers.target" ];
    };

    systemd.user.services.ai-setup-ci-export = lib.mkIf exportEnabled {
      Unit.Description = "Send new local CI run records to the private telemetry collector";
      Service = {
        Type = "oneshot";
        ExecStart = lib.concatStringsSep " " [
          "${aiSetupCi}/bin/ai-setup-ci export --auto"
          "--max-age-days ${toString cfg.ci.export.maxAgeDays}"
          "--max-records ${toString cfg.ci.export.maxRecords}"
          "--backfill-days ${toString cfg.ci.export.backfillDays}"
        ];
        Environment = [
          "PATH=${servicePath}"
          "\"AI_SETUP_TELEMETRY_ENDPOINT=${cfg.telemetry.endpoint}\""
        ];
        Nice = 19;
        IOSchedulingClass = "idle";
        CPUWeight = 10;
        TimeoutStartSec = 150;
        NoNewPrivileges = true;
      };
    };

    systemd.user.timers.ai-setup-ci-export = lib.mkIf exportEnabled {
      Unit.Description = "Export local CI run records";
      Timer = {
        OnCalendar = cfg.ci.export.onCalendar;
        RandomizedDelaySec = "1min";
        Persistent = false;
      };
      Install.WantedBy = [ "timers.target" ];
    };

    home.activation.aiSetupLink = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
      if [ -d ${lib.escapeShellArg cfg.checkout}/.git ]; then
        AI_SETUP_DIR=${lib.escapeShellArg cfg.checkout} run ${aiSetup}/bin/ai-setup link || true
      fi
    '';
  };
}
