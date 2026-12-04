{
  description = "Umbra MicroModem persistent Asus X555LA disk";
  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";
  inputs.home-manager.url = "github:nix-community/home-manager/release-26.11";
  inputs.home-manager.inputs.nixpkgs.follows = "nixpkgs";
  outputs = { nixpkgs, home-manager, ... }: {
    nixosConfigurations.asus-x555la = nixpkgs.lib.nixosSystem {
      system = "x86_64-linux";
      modules = [
        ./packaging/image/headless.nix
        ./packaging/image/hardware.nix
        ./packaging/privileged/nixos.nix
        home-manager.nixosModules.home-manager
      ];
    };
  };
}
