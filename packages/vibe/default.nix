# Wrapper around mistral-vibe from numtide's llm-agents.nix, same as packages/pi.
# Vibe shells out to node and git, so without them on the system it fails at
# runtime; the upstream package only needs python. Suffix: tools already on
# PATH win, these are the fallback.
#
# Deliberately input-free: the caller resolves the flake input and passes the
# base package in as `vibe`.
{
  pkgs,
  lib,
  vibe,
}:
pkgs.symlinkJoin {
  name = "vibe-${vibe.version}";
  paths = [ vibe ];
  nativeBuildInputs = [ pkgs.makeWrapper ];
  postBuild = ''
    wrapProgram $out/bin/vibe --suffix PATH : ${
      lib.makeBinPath [
        pkgs.nodejs
        pkgs.git
      ]
    }
  '';
}
