# DecisionEngine FP8 — Red vs. Blue Cyber Range Demo (VHS Tape)
# Renders both MP4 (for Keynote/PowerPoint slides) and GIF (for README/social).
#
# Run:
#   vhs scripts/arena_demo.tape

Output arena_demo.mp4
Output arena_demo.gif

Set Shell "bash"
Set FontSize 16
Set Width 1600
Set Height 900
Set Padding 18
Set Framerate 30
Set WindowBar Colorful
Set BorderRadius 10
Set Theme "Catppuccin Mocha"

Type "docker compose -f docker-compose.arena.yml run --rm arena-tui --duration 40 --bulk 3 --delay 0.4"
Sleep 400ms
Enter

# Let RED and BLUE battle live across the Docker firing range
Sleep 44s
