{ pkgs, lib }:

pkgs.stdenv.mkDerivation {
  pname = "presence-sound";
  version = "0.1.0";
  src = ./.;

  nativeBuildInputs = [
    pkgs.makeWrapper
    pkgs.python3
  ];

  dontConfigure = true;
  dontBuild = true;
  doCheck = true;

  checkPhase = ''
    runHook preCheck
    PYTHONPATH=. python3 -m unittest discover -s tests -v
    runHook postCheck
  '';

  installPhase = ''
    runHook preInstall

    mkdir -p $out/bin $out/share/presence-sound/clips
    cp $src/presence_sound.py $out/share/presence-sound/presence_sound.py
    python3 $src/generate_test_clips.py $out/share/presence-sound/clips

    makeWrapper ${pkgs.python3}/bin/python3 $out/bin/presence-sound \
      --add-flags "$out/share/presence-sound/presence_sound.py" \
      --prefix PATH : ${
        lib.makeBinPath [
          pkgs.pipewire
          pkgs.systemd
          pkgs.ustreamer
        ]
      } \
      --set PRESENCE_SOUND_TEST_CLIPS "$out/share/presence-sound/clips" \
      --set TZ "Europe/Paris" \
      --set TZDIR "${pkgs.tzdata}/share/zoneinfo"

    runHook postInstall
  '';

  meta = {
    description = "Manually enabled presence sounds and a localhost webcam stream";
    mainProgram = "presence-sound";
  };
}
