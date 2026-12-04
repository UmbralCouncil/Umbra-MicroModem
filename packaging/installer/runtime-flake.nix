{
  description = "Umbra MicroModem setup runtime and NixOS module";
  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";
  outputs = { nixpkgs, ... }: {
    packages = nixpkgs.lib.genAttrs [ "x86_64-linux" "aarch64-linux" "armv7l-linux" ] (system:
      let pkgs = import nixpkgs { inherit system; }; in rec {
        setup-runtime = pkgs.python3.withPackages (p: [ p.pyside6 ]);
        rust-backend = pkgs.rustPlatform.buildRustPackage {
          pname = "micromodem-rust-backend";
          version = "0.1.0";
          src = pkgs.lib.fileset.toSource {
            root = ./packaging/rust-backend;
            fileset = pkgs.lib.fileset.unions [
              ./packaging/rust-backend/Cargo.toml
              ./packaging/rust-backend/Cargo.lock
              ./packaging/rust-backend/src
              ./packaging/rust-backend/tests
            ];
          };
          cargoLock.lockFile = ./packaging/rust-backend/Cargo.lock;
        };
        default = setup-runtime;
      });
    nixosModules.default = import ./packaging/privileged/nixos.nix;
    checks = nixpkgs.lib.genAttrs [ "x86_64-linux" "aarch64-linux" "armv7l-linux" ] (system:
      let pkgs = import nixpkgs { inherit system; }; in {
        packaged-runtime = import ./packaging/privileged/check.nix { inherit pkgs; };
      });
  };
}
