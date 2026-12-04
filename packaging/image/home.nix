{ ... }:
{
  imports = [ ./modules/desktop/home-niri.nix ];
  home.username = "taptsecd";
  home.homeDirectory = "/home/taptsecd";
  home.stateVersion = "26.11";
  programs.home-manager.enable = true;
}
