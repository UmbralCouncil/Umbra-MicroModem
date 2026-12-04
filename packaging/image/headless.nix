{ pkgs, ... }:
{
  system.stateVersion = "26.05";
  networking.hostName = "umbra-micromodem";
  networking.networkmanager.enable = true;
  networking.firewall.enable = true;
  time.timeZone = "America/Chicago";

  boot.initrd.availableKernelModules = [ "ahci" "xhci_pci" "ehci_pci" "usbhid" "sd_mod" ];
  boot.loader.grub.enable = true;
  boot.loader.grub.efiSupport = true;
  boot.loader.grub.efiInstallAsRemovable = true;
  boot.loader.efi.canTouchEfiVariables = false;

  fileSystems."/" = {
    device = "/dev/disk/by-label/UMBRA_ROOT";
    fsType = "ext4";
  };
  fileSystems."/boot" = {
    device = "/dev/disk/by-label/UMBRA_EFI";
    fsType = "vfat";
    options = [ "umask=0077" ];
  };

  hardware.enableRedistributableFirmware = true;
  programs.niri.enable = true;
  services.xserver.enable = true;
  services.xserver.excludePackages = [ pkgs.xterm ];
  services.displayManager.sddm.enable = true;
  services.displayManager.defaultSession = "niri";
  services.displayManager.autoLogin = { enable = true; user = "taptsecd"; };
  services.getty.autologinUser = "taptsecd";
  security.polkit.enable = true;
  services.gnome.gnome-keyring.enable = true;
  security.rtkit.enable = true;
  services.pipewire = {
    enable = true;
    alsa.enable = true;
    pulse.enable = true;
  };
  hardware.bluetooth.enable = true;
  services.blueman.enable = true;
  zramSwap.enable = true;
  services.openssh.enable = true;
  services.openssh.settings.PasswordAuthentication = false;
  services.openssh.settings.KbdInteractiveAuthentication = false;
  services.openssh.settings.PermitRootLogin = "no";
  services.openssh.openFirewall = true;

  users.users.taptsecd = {
    isNormalUser = true;
    extraGroups = [ "wheel" "networkmanager" "micromodem" ];
  };
  # First boot has SSH key access but no local password. The user can set a
  # password and tighten sudo policy after confirming headless access.
  security.sudo.wheelNeedsPassword = false;
  home-manager.useGlobalPkgs = true;
  home-manager.useUserPackages = true;
  home-manager.users.taptsecd = import ./home.nix;

  services.micromodem = {
    enable = true;
    users = [ "taptsecd" ];
    installDesktop = true;
  };

  fonts.packages = [ pkgs.nerd-fonts.jetbrains-mono ];
  environment.systemPackages = with pkgs; [
    git curl vim tmux
    kitty pcmanfm wofi swaybg waybar mako networkmanagerapplet
    polkit_gnome swaylock-effects brightnessctl pavucontrol
    xwayland-satellite
  ];
}
