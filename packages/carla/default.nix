{ pkgs }:
pkgs.symlinkJoin {
  name = "carla-wrapped";
  paths = [ pkgs.carla ];
  nativeBuildInputs = [ pkgs.makeWrapper ];
  postBuild = ''
    wrapProgram $out/bin/carla --prefix LD_LIBRARY_PATH : ${
      pkgs.lib.makeLibraryPath [
        pkgs.curl
      ]
    }
  '';
}
