{ self, ... }:
{
  flake.nixosModules.jjazzlab =
    { pkgs, ... }:
    let
      # not in nixpkgs: repackaged upstream portable bundle, see packages/jjazzlab
      jjazzlab = self.packages.${pkgs.stdenv.hostPlatform.system}.jjazzlab;
    in
    {
      config = {
        environment.systemPackages = [ jjazzlab ];
      };
    };
}
