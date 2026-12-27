from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageFilter, ImageOps


def compose_frame(path: Path, size: tuple[int, int], rotation: int = 0, fit: str = "contain") -> Image.Image:
    with Image.open(path) as loaded:
        source = ImageOps.exif_transpose(loaded).convert("RGB")
    if rotation:
        source = source.rotate(-rotation, expand=True)
    if fit == "cover":
        return ImageOps.fit(source, size, method=Image.Resampling.LANCZOS)
    if fit != "contain":
        raise ValueError("fit must be contain or cover")
    background = ImageOps.fit(source, size, method=Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(24))
    foreground = source.copy()
    foreground.thumbnail(size, Image.Resampling.LANCZOS)
    x = (size[0] - foreground.width) // 2
    y = (size[1] - foreground.height) // 2
    background.paste(foreground, (x, y))
    return background


class DisplayLoop:
    def __init__(self, store, pairing_code: str, size: tuple[int, int] = (1280, 800)):
        self.store = store
        self.pairing_code = pairing_code
        self.size = size
        self.index = 0
        self.force_next = False
        self.running = True

    def next_photo(self) -> None:
        self.force_next = True

    async def run(self) -> None:
        import asyncio
        import pygame

        pygame.init()
        screen = pygame.display.set_mode(self.size, pygame.FULLSCREEN)
        pygame.mouse.set_visible(False)
        clock = pygame.time.Clock()
        elapsed = 0.0
        current_id = None
        while self.running:
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    self.running = False
            photos = self.store.list_photos()
            settings = self.store.get_settings()
            interval = int(settings["interval_seconds"])
            if not photos:
                screen.fill((20, 23, 20))
                font = pygame.font.Font(None, 52)
                small = pygame.font.Font(None, 30)
                screen.blit(font.render("Sindri Photo Frame", True, (233, 227, 214)), (72, 280))
                screen.blit(small.render(f"Open http://sindri-frame.local:8787  Pairing code: {self.pairing_code}", True, (181, 139, 85)), (72, 350))
                pygame.display.flip()
            else:
                self.index %= len(photos)
                photo = photos[self.index]
                if current_id != photo.id or self.force_next:
                    if self.force_next:
                        self.index = (self.index + 1) % len(photos)
                        photo = photos[self.index]
                        self.force_next = False
                    composed = compose_frame(self.store.photo_path(photo), self.size, int(settings["rotation"]), str(settings["fit"]))
                    surface = pygame.image.fromstring(composed.tobytes(), composed.size, composed.mode)
                    screen.blit(surface, (0, 0))
                    pygame.display.flip()
                    current_id = photo.id
                    elapsed = 0.0
                elapsed += clock.get_time() / 1000
                if elapsed >= interval:
                    self.index = (self.index + 1) % len(photos)
                    current_id = None
            clock.tick(20)
            await asyncio.sleep(0)
        pygame.quit()
