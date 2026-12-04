{ pkgs }:
let
  evaluated = import (pkgs.path + "/nixos/lib/eval-config.nix") {
    system = pkgs.stdenv.hostPlatform.system;
    modules = [ ./nixos.nix {
      services.micromodem.enable = true;
      system.stateVersion = "26.05";
    } ];
  };
  command = evaluated.config.systemd.services.micromodem.serviceConfig.ExecStart;
  path = builtins.head (builtins.match "(.+)/bin/micromodem-helper-rs" command);
  helper = builtins.appendContext path (builtins.getContext command);
in pkgs.runCommand "micromodem-packaged-runtime-check" {} ''
  test -x ${helper}/bin/micromodem-helper-rs
  test "${command}" = "${helper}/bin/micromodem-helper-rs"
  touch $out
''
