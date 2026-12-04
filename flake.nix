{
  description = "Umbra MicroModem development and release environment";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" "armv7l-linux" ];
      forAllSystems = nixpkgs.lib.genAttrs systems;
    in {
      checks = forAllSystems (system:
        let pkgs = import nixpkgs { inherit system; }; in {
          packaged-runtime = import ./packaging/privileged/check.nix { inherit pkgs; };
        });

      nixosModules.default = import ./packaging/privileged/nixos.nix;
      nixosModules.micromodem = self.nixosModules.default;

      devShells = forAllSystems (system:
        let
          pkgs = import nixpkgs { inherit system; };

          # Native runtime dependencies needed by Electron / Chromium on NixOS.
          electronLibs = with pkgs; [
            alsa-lib
            atk
            cairo
            cups
            dbus
            expat
            fontconfig
            freetype
            gdk-pixbuf
            glib
            gtk3
            nspr
            nss
            pango
            systemd
            libX11
            libXcomposite
            libXcursor
            libXdamage
            libXext
            libXfixes
            libXi
            libXrandr
            libXrender
            libXtst
            libxcb
            libxshmfence
          ];
        in {
        default = pkgs.mkShell {
        packages = with pkgs; [
          cargo
          rustc
          pkg-config
          nodejs
          libGL libxkbcommon wayland
          libx11 libxi libxcursor libxrandr
        ];

        shellHook = ''
          export MICROMODEM_DEV_SHELL=1

          export LD_LIBRARY_PATH="${nixpkgs.lib.makeLibraryPath (with pkgs; [ libGL libxkbcommon wayland libx11 libxi libxcursor libxrandr ])}:${nixpkgs.lib.makeLibraryPath electronLibs}''${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"

          echo "Umbra MicroModem dev shell — cargo $(cargo --version | cut -d' ' -f2) — node $(node --version)"
        '';
        };
      });

      packages = forAllSystems (system:
        let pkgs = import nixpkgs { inherit system; };
        in rec {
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
          rust-backend-static = pkgs.pkgsStatic.rustPlatform.buildRustPackage {
            pname = "micromodem-rust-backend-static";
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
          scanner = pkgs.pkgsStatic.rustPlatform.buildRustPackage {
            pname = "micromodem-scanner";
            version = "1.0.1";
            src = pkgs.lib.fileset.toSource {
              root = ./.;
              fileset = pkgs.lib.fileset.unions [ ./Cargo.toml ./Cargo.lock ./src ];
            };
            cargoLock.lockFile = ./Cargo.lock;
          };
          setup-runtime = pkgs.python3.withPackages (p: [ p.pyside6 ]);
          release = pkgs.runCommand "micromodem-server-1.0.1" {
            nativeBuildInputs = [ pkgs.gnutar pkgs.gzip ];
          } ''
            release_root="$TMPDIR/micromodem-server-1.0.1"
            mkdir -p "$release_root/gateway/downstream" "$out"
            cp ${./gateway/compose.yml} "$release_root/gateway/compose.yml"
            cp ${./gateway/.env.example} "$release_root/gateway/.env.example"
            cp ${./gateway/micromodem-gateway} "$release_root/gateway/micromodem-gateway"
            cp ${./gateway/downstream/Dockerfile} "$release_root/gateway/downstream/Dockerfile"
            cp ${./gateway/downstream/entrypoint.sh} "$release_root/gateway/downstream/entrypoint.sh"
            cp ${./gateway/release-launcher} "$release_root/micromodem"
            cp ${./gateway/RELEASE.md} "$release_root/README.md"
            chmod 0755 "$release_root/micromodem" "$release_root/gateway/micromodem-gateway" \
              "$release_root/gateway/downstream/entrypoint.sh"
            tar -C "$TMPDIR" -czf "$out/micromodem-server-1.0.1.tar.gz" micromodem-server-1.0.1
            sha256sum "$out/micromodem-server-1.0.1.tar.gz" \
              > "$out/micromodem-server-1.0.1.tar.gz.sha256"
          '';
          default = release;
        });
    };
}
