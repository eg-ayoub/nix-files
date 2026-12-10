{ ... }:
{
  # key: imported by both ayoub-user and starship-zsh on the desktops
  flake.nixosModules.zsh =
    { ... }:
    {
      key = "zsh";
      config = {
        programs.zsh.enable = true;
      };
    };
}
