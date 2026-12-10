AETHERSCRIPT AI - CLAP CONTROLLER - DEMO GUIDE
==============================================

Your project file gesture.py is NOT changed. The controller is a
separate program that starts and stops the packaged copy of it.


FOLDER STRUCTURE (final)
------------------------
C:\AetherScript AI\
  App\
    AetherScript_AI.exe            <- your existing project, packaged
    _internal\ ...                 <- its libraries (do not delete)
    contacts.txt                   <- copied from your project folder
    whatsapp_chrome_profile\       <- copied (keeps WhatsApp logged in)
    AetherScript_app.log           <- created at run time (what the app prints)
  Controller\
    AetherScript_Clap_Controller.exe
    _internal\ ...
    controller.log                 <- created at run time (what the controller did)

Your project folder (before building) needs:
  gesture.py  (unchanged)
  contacts.txt
  AetherScript_Clap_Controller.py
  build_app.bat


STEP 1 - TUNE THE CLAPS (do this first, takes 2 minutes, from source)
---------------------------------------------------------------------
In the VS Code terminal, in the environment where your project works:

    pip install sounddevice numpy
    python AetherScript_Clap_Controller.py --calibrate

 - Clap twice firmly, about half a second apart.
   You must see:   DOUBLE CLAP accepted
 - Speak normally, then loudly. It must NOT print "DOUBLE CLAP accepted".
 - Tap the table, close a door. It should not trigger (or not twice).
 - If real claps are missed:  lower CLAP_THRESHOLD (e.g. 0.20 -> 0.12)
 - If speech / noise triggers:  raise CLAP_THRESHOLD (e.g. 0.20 -> 0.30)
 - Keep your hands about 20-50 cm from the laptop microphone.
Settings are at the top of AetherScript_Clap_Controller.py.
Press Ctrl+C to stop calibration. No app is opened in this mode.

Quick source test (optional, before building):
    python AetherScript_Clap_Controller.py
Double clap -> it starts  python gesture.py  from the same folder.
Double clap again -> it closes it. (Stop it with Ctrl+C in that terminal.)


STEP 2 - BUILD
--------------
 1. Close Chrome windows opened by the project (they lock the WhatsApp profile).
 2. Open a terminal in the project folder, activate your venv, then run:

        build_app.bat

    It runs these exact commands (shown here for reference):

    python -m PyInstaller --noconfirm --clean --onedir --console --name AetherScript_AI ^
      --collect-all mediapipe --collect-all selenium --collect-all edge_tts ^
      --collect-submodules pycaw --collect-submodules comtypes --collect-submodules deep_translator ^
      --hidden-import pyttsx3.drivers --hidden-import pyttsx3.drivers.sapi5 ^
      --hidden-import win32com.client --hidden-import pythoncom --hidden-import pywintypes ^
      gesture.py

    python -m PyInstaller --noconfirm --clean --onedir --noconsole ^
      --name AetherScript_Clap_Controller --collect-all sounddevice ^
      AetherScript_Clap_Controller.py

 3. Wait (several minutes; mediapipe makes it big, around 0.5 - 1 GB).
 4. Result: release\AetherScript AI\  (App + Controller folders).


STEP 3 - INSTALL
----------------
 1. Copy  release\AetherScript AI  to  C:\AetherScript AI
    (a normal writable folder, NOT Program Files).
 2. Test the app alone first: run  C:\AetherScript AI\App\AetherScript_AI.exe
    It must behave exactly like the VS Code version. Press q in its window to quit.
 3. Install the controller (no admin needed): open a terminal and run

        "C:\AetherScript AI\Controller\AetherScript_Clap_Controller.exe" --install-startup

    A message box confirms. The controller is now running and will start by
    itself at every Windows sign-in, with no visible window.
 4. Remove later with:   ...AetherScript_Clap_Controller.exe --uninstall-startup


STEP 4 - TESTS (do all of these before the demo)
------------------------------------------------
 1. OPEN:        Double clap. Within a few seconds the camera window opens and the
                 app speaks its welcome.
 2. CLOSE:       Wait until it has finished speaking, double clap. The window closes
                 within about 8 seconds. Check Task Manager: no AetherScript_AI.exe,
                 chromedriver or automation Chrome left over.
                 Your own Chrome / VS Code must still be open (they are never touched).
 3. MANUAL CLOSE: Open with claps, then press q in the camera window.
                 Double clap again -> it opens again (controller notices it was closed).
 4. CRASH:       Open with claps, then in Task Manager end "AetherScript_AI.exe".
                 Double clap -> it opens again.
 5. FALSE CLAPS: Talk normally, laugh, clap once, tap the desk, play music.
                 Nothing should open. Clapping 3 times quickly is ignored on purpose.
 6. APP SPEAKING: Open the app and let it talk loudly (guide). It must not close itself.
                 If it does, raise CLAP_THRESHOLD or lower the speaker volume.
 7. RESTART:     Restart Windows. Do NOT open anything. Sign in, wait ~30 seconds,
                 double clap -> the app opens. Check
                 C:\AetherScript AI\Controller\controller.log if it does not.


FINAL DEMO CHECKLIST
--------------------
 [ ] Chrome is installed; the laptop was online once with the app (chromedriver downloads)
 [ ] Windows Settings > Privacy > Microphone > "Let desktop apps access your microphone" = ON
 [ ] Windows Settings > Privacy > Camera > desktop apps allowed
 [ ] contacts.txt is in C:\AetherScript AI\App
 [ ] WhatsApp was opened once from the packaged app and is logged in
 [ ] Speaker volume set; claps tuned on THIS laptop in THIS room
 [ ] Close any other program using the camera or microphone
 [ ] Run all tests in STEP 4 once on the demo laptop
 [ ] Keep a backup: keyboard fallback is unchanged - run AetherScript_AI.exe by hand


IMPORTANT NOTES
---------------
 * If you build on one laptop and demo on ANOTHER: the saved WhatsApp login does not
   transfer between Windows users/PCs (Chrome encrypts it per user). Link WhatsApp again
   once on the demo laptop (scan the QR code, then it stays logged in).
 * If you change gesture.py later, run build_app.bat again.
 * If a double clap does nothing: open Controller\controller.log. It says whether the
   microphone is listening, whether claps were heard, and why it did or did not start.
 * If the app opens but behaves differently, read App\AetherScript_app.log (everything
   the app prints) and compare with the VS Code terminal.
 * The controller only closes the app it started. If you opened AetherScript AI by hand,
   a double clap will not start a second copy and will not close yours.
 * Closing: the controller sends the app its own quit key (q) so it shuts down WhatsApp
   cleanly. Only if that fails after 8 seconds, it force-closes that one process and its
   children (its own chromedriver / Chrome), nothing else.