{ callPackage, runCommand, python3 }:

runCommand "ai-setup-entry-tests" {
  nativeBuildInputs = [ python3 ];
  AI_SETUP_TEST_PACKAGE = "${callPackage ./package.nix { }}/bin/ai-setup";
  AI_SETUP_TEST_CONFIGURED = "${callPackage ./package.nix { environmentDefaults = { AI_SETUP_DIR = "/configured"; }; }}/bin/ai-setup";
} ''
  mkdir bin tests
  cp ${../bin/ai-setup-ci.py} bin/ai-setup-ci.py
  cp ${../tests/test_ci.py} tests/test_ci.py
  python3 -m unittest -v tests.test_ci.StartupFileTests
  touch $out
''
