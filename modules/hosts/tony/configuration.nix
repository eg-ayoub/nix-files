{ inputs, self, ... }:
{
  flake.nixosConfigurations.tony = inputs.nixpkgs.lib.nixosSystem {
    modules = [
      # ryzen 5 9600x
      inputs.nixos-hardware.nixosModules.common-cpu-amd
      inputs.nixos-hardware.nixosModules.common-cpu-amd-pstate
      # temporary disable while https://github.com/NixOS/nixpkgs/issues/575192 is fixed
      # inputs.nixos-hardware.nixosModules.common-cpu-amd-zenpower
      # 9070xt
      inputs.nixos-hardware.nixosModules.common-gpu-amd
      # ssd
      inputs.nixos-hardware.nixosModules.common-pc-ssd
      self.nixosModules.hostTony
    ];
  };

  flake.nixosModules.hostTony =
    { pkgs, ... }:
    {

      imports = with self.nixosModules; [
        systemd-boot
        ayoub-user
        networking
        audio
        musnix
        locale
        nix
        update-reminder
        ssh
        polkit
        gpg

        # utils
        wine
        terminal-toolbox
        zellij
        opencode
        pi
        openrgb

        # virt
        containers

        # dev
        nvim
        language-servers

        # term
        starship-zsh

        # desktop
        plasma6

        # apps
        godot
        vial
        nsusb
        kitty
        jellyfin-desktop
        obs
        vlc
        carla
        discord
        element
        chromium
        steam
        deluge
        vpn
        # rpcs3 # intentional: not needed for now
        lutris
        zen-browser
        gimp
        strata
        jan

        # services
        tailscale
      ];

      # tony streams games to the Steam Deck
      app.steam.remote-play = true;
      app.discord.itf = "wlp9s0";

      hardware.enableAllFirmware = true;

      boot.kernelPackages = pkgs.linuxPackages_latest;

      networking.hostName = "tony";

      system.stateVersion = "23.11";
    };
}
