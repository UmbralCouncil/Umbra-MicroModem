{ config, lib, pkgs, ... }:
let
  cfg = config.services.micromodem;
  gateway = pkgs.runCommand "micromodem-gateway" {} ''
    mkdir -p $out/downstream
    cp ${../../gateway/micromodem-gateway} $out/micromodem-gateway
    substituteInPlace $out/micromodem-gateway --replace-fail '#!/bin/sh' '#!${pkgs.runtimeShell}'
    chmod 755 $out/micromodem-gateway
    cp ${../../gateway/compose.yml} $out/compose.yml
    cp ${../../gateway/.env.example} $out/env.example
    cp ${../../gateway/downstream/Dockerfile} $out/downstream/Dockerfile
    cp ${../../gateway/downstream/entrypoint.sh} $out/downstream/entrypoint.sh
  '';
  legacy = pkgs.runCommand "micromodem-legacy-gateway" {} ''
    mkdir -p $out
    ${lib.optionalString (builtins.pathExists ../../gateway-legacy) ''
      cp -R ${../../gateway-legacy}/. $out/
      substituteInPlace $out/micromodem-gateway \
        --replace-fail '#!/bin/sh' '#!${pkgs.runtimeShell}' \
        --replace-fail '$script_dir/.env' '/var/lib/micromodem/gateway/.env' \
        --replace-fail '$script_dir/runtime' '/var/lib/micromodem/gateway/runtime' \
        --replace-fail '$script_dir/blocked-clients' '/var/lib/micromodem/gateway/blocked-clients' \
        --replace-fail '$script_dir/ssh-clients' '/var/lib/micromodem/gateway/ssh-clients'
      chmod +x $out/micromodem-gateway
    ''}
  '';
  helper = pkgs.rustPlatform.buildRustPackage {
    pname = "micromodem-rust-helper";
    version = "0.1.0";
    src = pkgs.lib.fileset.toSource {
      root = ../rust-backend;
      fileset = pkgs.lib.fileset.unions [
        ../rust-backend/Cargo.toml
        ../rust-backend/Cargo.lock
        ../rust-backend/src
        ../rust-backend/tests
      ];
    };
    cargoLock.lockFile = ../rust-backend/Cargo.lock;
    MM_ASSETS = "${gateway}";
    MM_LEGACY_GATEWAY = "${legacy}/micromodem-gateway";
    MM_RESOLVCONF = "${pkgs.openresolv}/bin/resolvconf";
    MM_PATH = lib.makeBinPath (with pkgs; [ openresolv bash coreutils iproute2 nftables docker docker-compose systemd networkmanager procps util-linux kmod ]);
  };
  desktop = pkgs.runCommand "micromodem-desktop" {} ''
    mkdir -p $out/lib/micromodem $out/bin $out/share/applications $out/share/icons/hicolor/256x256/apps
    cp -R ${../../desktop}/app ${../../desktop}/bin $out/lib/micromodem/
    cat > $out/bin/micromodem-gui <<SCRIPT
    #!${pkgs.runtimeShell}
    export MICROMODEM_SCANNER=$out/lib/micromodem/bin/micromodem
    unset ELECTRON_RUN_AS_NODE
    exec ${pkgs.electron}/bin/electron $out/lib/micromodem/app "\$@"
    SCRIPT
    chmod +x $out/bin/micromodem-gui
    cp ${../installer/micromodem.desktop} $out/share/applications/micromodem.desktop
    cp ${../../icons/icon.png} $out/share/icons/hicolor/256x256/apps/micromodem.png
  '';

in {
  options.services.micromodem = {
    enable = lib.mkEnableOption "Umbra MicroModem scoped privileged gateway socket";
    routedServices = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [];
      description = "Services the desktop may restart into the gateway network namespace.";
    };
    installDesktop = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = "Install the prebuilt desktop included in the setup archive.";
    };
    users = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [];
      description = "Local users authorized to control gateway networking. Stored Wi-Fi keys are never returned.";
    };
  };
  config = lib.mkIf cfg.enable {
    environment.etc."micromodem/route-services.json".text = builtins.toJSON cfg.routedServices;
    virtualisation.docker.enable = true;
    environment.systemPackages = lib.optional cfg.installDesktop desktop;
    users.groups.micromodem.members = cfg.users;
    systemd.tmpfiles.rules = [ "d /var/lib/micromodem 0700 root root -" ];
    systemd.sockets.micromodem = {
      description = "Umbra MicroModem scoped control socket";
      wantedBy = [ "sockets.target" ];
      socketConfig = {
        ListenStream = "/run/micromodem/control.sock";
        SocketUser = "root";
        SocketGroup = "micromodem";
        SocketMode = "0660";
        DirectoryMode = "0755";
      };
    };
    systemd.services.micromodem = {
      description = "Umbra MicroModem scoped privileged helper";
      requires = [ "micromodem.socket" ];
      after = [ "docker.service" ];
      preStart = ''
        install -d -m 0700 /etc/micromodem /var/lib/micromodem/gateway
        ${helper}/bin/micromodem-helper-rs --migrate-legacy
      '';
      path = [ pkgs.coreutils ];
      serviceConfig = {
        ExecStart = "${helper}/bin/micromodem-helper-rs";
        User = "root";
        Group = "root";
        ConfigurationDirectory = "micromodem";
        ConfigurationDirectoryMode = "0700";
        StateDirectory = "micromodem";
        StateDirectoryMode = "0700";
        UMask = "0077";
        NoNewPrivileges = true;
        ProtectHome = true;
        ProtectSystem = true;
        PrivateTmp = true;
        RestrictAddressFamilies = [ "AF_UNIX" "AF_NETLINK" "AF_INET" "AF_INET6" ];
      };
    };
  };
}
