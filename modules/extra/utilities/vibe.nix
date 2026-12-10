{ self, ... }:
{
  flake.nixosModules.vibe =
    { pkgs, ... }:
    let
      # numtide's mistral-vibe with node and git added to its PATH (packages/vibe, exposed in modules/flake)
      vibe = self.packages.${pkgs.stdenv.hostPlatform.system}.vibe;
    in
    {
      imports = [ self.nixosModules.llm-agents-cache ];

      config = {
        environment.systemPackages = [ vibe ];
      };
    };
}
