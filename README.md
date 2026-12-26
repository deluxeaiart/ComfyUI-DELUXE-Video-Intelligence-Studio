# DELUXE AI ART · Video Intelligence Studio
![DELUXE Video Intelligence Studio](./deluxe-studio.png)
Understands any video, shot by shot. Load a video, press **Analyze video**, and get:

- a **timeline** of every shot, with a picture for each
- a **description** of every shot: subject, action, setting, camera, lighting, objects
- a **story summary** of the whole video
- a **storyboard text** you can paste into any image or chat tool
- **one prompt per shot**
- exports as TXT and JSON

It works on every kind of video: film, documentary, animation, phone clips. Everything runs on your own computer.

## Install

1. Close ComfyUI.
2. Copy the folder `ComfyUI-DELUXE-Video-Intelligence-Studio` into `ComfyUI/custom_nodes/`.
3. Start ComfyUI.

No extra packages, no installer, no downloads.

## What you need: one vision model file

Put a complete **Qwen3-VL** text-encoder file (2B, 4B or 8B) into `ComfyUI/models/text_encoders/`. The 4B file is a good start.
Without a model you still get the cuts and one picture per shot, but no descriptions.

Files made for video generation (for example a MiniMax H3 text encoder) cannot describe pictures. The studio marks them with ✗.

## How to use

**Quickest way:** in ComfyUI open **Templates** and pick **DELUXE Video Intelligence Studio** under this pack, or drag `example_workflows/DELUXE_Video_Intelligence_Studio.json` onto the canvas. The studio is ready; continue at step 3.

**Or add it yourself:**

1. Right-click the canvas → **Add Node** → **DELUXE AI ART** → **Video Intelligence** → **Video Intelligence Studio**.
2. Make the node large. The studio is inside it.
3. **Video:** click the box or drop a video on it (MP4, MOV, WEBM, MKV, AVI, M4V). Or pick a video that is already in your ComfyUI `input` folder.
4. **What matters:** *Deep analysis*, *Quick scan*, *Director mode* (framing and angles) or *Motion and camera*.
5. **Vision model:** pick your Qwen3-VL file. Files marked ✓ look like a vision model.
6. Press **Analyze video**. A bar shows the progress. **Stop** pauses; **Continue** carries on where it stopped.

### Reading the result

- Click a shot in the **timeline** to jump to it. While the video plays, the shot shown follows along.
- **Shot** tab: the description of the current shot. Every field is editable: change a sentence, press **Save corrections**. Your text is used in all exports.
- **Full analysis**: the complete text. **Prompts**: one prompt per shot with a Copy button. **Storyboard**: the text for a storyboard.
- Buttons at the bottom copy the storyboard, shot prompts or analysis, or export JSON / TXT.
- Space plays and pauses the video.
- An orange dot on a shot means the model was not sure about something. Check that shot.

### More settings

- **Pictures per shot:** more pictures give better descriptions and take longer.
- **Cut sensitivity:** higher finds more cuts. Dissolves and fades are found too.
- **Longest shot:** longer takes are split into parts so each description stays precise.
- **Look closely at:** tell the model what to watch, for example "hands and objects".

## Good to know

- Descriptions are written by an AI model and can be wrong. Read the shots that matter.
- The video player shows what your browser can play. H.264 MP4 and WebM always work. Other formats are still analysed, but may not play in the preview.
- Do not start an analysis while ComfyUI is generating. Both use the graphics card.
- Earlier analyses are listed on the left, so you can open them again.

## Your files

Everything is saved in `ComfyUI/output/DELUXE_Video_Intelligence_Studio/`:
`uploads` holds the videos you loaded, `jobs` holds the analyses and pictures. You can delete these folders at any time.
Nothing is sent over the internet.

## If something goes wrong

- **The studio window stays empty:** restart ComfyUI and press Ctrl+F5 in the browser.
- **"This file cannot describe pictures":** you picked the wrong file. Choose a complete Qwen3-VL file.
- **Out of memory:** choose a smaller Qwen3-VL file (2B or 4B), or fewer pictures per shot.
- **No models in the list:** check that the file is in `models/text_encoders`, then reload the page.

## License

MIT. See the `LICENSE` file. The Qwen3-VL model files you download separately come with their own license from their publisher.
