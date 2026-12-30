{
  lib,
  stdenvNoCC,
  fetchurl,
  jdk25,
  fluidsynth,
  makeWrapper,
  makeDesktopItem,
  unzip,
}:

let
  desktopItem = makeDesktopItem {
    name = "jjazzlab";
    desktopName = "JJazzLab";
    genericName = "Backing tracks generator";
    comment = "Generate backing tracks for any song";
    exec = "jjazzlab";
    icon = "jjazzlab";
    categories = [
      "AudioVideo"
      "Audio"
      "Music"
    ];
    keywords = [
      "midi"
      "backing track"
      "jazz"
      "accompaniment"
    ];
  };
in
stdenvNoCC.mkDerivation rec {
  pname = "jjazzlab";
  version = "5.2.1";

  # Upstream's portable Linux bundle (NetBeans Platform app + bundled Temurin JRE).
  # Not in nixpkgs; building from source needs the whole Maven/NetBeans reactor,
  # so we repackage the release bundle and run it on nixpkgs' jdk25.
  src = fetchurl {
    url = "https://github.com/jjazzboss/JJazzLab/releases/download/${version}/JJazzLab-${version}-linux-x64.tar.xz";
    hash = "sha256-u5XKXxjJ+hdeWnAAL6bDhy7RrriIdNY+p9ScvJL7KYs=";
  };

  nativeBuildInputs = [
    makeWrapper
    unzip
  ];

  dontBuild = true;

  installPhase = ''
    runHook preInstall

    # Run on nixpkgs' jdk25 instead of the bundled Temurin JRE (191M).
    # The NetBeans launcher reads jdkhome from etc/jjazzlab.conf; nixpkgs'
    # openjdk keeps its JDK home under lib/openjdk.
    rm -rf jdk
    substituteInPlace etc/jjazzlab.conf \
      --replace-fail 'jdkhome="jdk"' 'jdkhome="${jdk25}/lib/openjdk"'

    mkdir -p $out/share
    cp -a . $out/share/jjazzlab

    # App icon: the About dialog image from the app base jar
    mkdir -p $out/share/icons/hicolor/256x256/apps $out/share/pixmaps
    unzip -p $out/share/jjazzlab/jjazzlab/modules/org-jjazzlab-app-base.jar \
      org/jjazz/base/api/actions/resources/DefaultAboutImage.png \
      > $out/share/icons/hicolor/256x256/apps/jjazzlab.png
    ln -s ../icons/hicolor/256x256/apps/jjazzlab.png $out/share/pixmaps/jjazzlab.png

    mkdir -p $out/bin
    # platform's libflatlaf native lib NEEDs libjawt.so from the JDK at runtime;
    # the embedded synth (FluidSynthJava) loads the system libfluidsynth, which
    # upstream does not bundle on Linux: it only searches /usr/lib etc., so we
    # point it at nixpkgs' fluidsynth via its fluidsynthlib.path property
    makeWrapper $out/share/jjazzlab/bin/jjazzlab $out/bin/jjazzlab \
      --prefix LD_LIBRARY_PATH : "${jdk25}/lib/openjdk/lib" \
      --add-flags "-J-Dfluidsynthlib.path=${fluidsynth}/lib/libfluidsynth.so.3"

    mkdir -p $out/share/applications
    cp ${desktopItem}/share/applications/jjazzlab.desktop $out/share/applications/

    runHook postInstall
  '';

  meta = {
    description = "Automatic backing tracks generation for practice and jamming";
    homepage = "https://www.jjazzlab.org";
    license = lib.licenses.lgpl21;
    mainProgram = "jjazzlab";
    platforms = [ "x86_64-linux" ];
    sourceProvenance = [ lib.sourceProvenance.binaryNativeCode ];
  };
}
