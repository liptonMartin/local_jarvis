import asyncio
import importlib.util
import struct
import unittest
from types import SimpleNamespace

from jarvis.audio import AudioUnavailable, DEVICE_BLOCK, SPEECH_BLOCK, WasapiInput
from jarvis.output import LocalSpeechOutput, WasapiPlayer

TIMING = SimpleNamespace(currentTime=4.0, inputBufferAdcTime=3.98, outputBufferDacTime=4.02)
STATUS = SimpleNamespace(input_overflow=False, output_underflow=False, output_overflow=False)


class Events:
    def __init__(self):
        self.names = []

    def event(self, name, **fields):
        self.names.append(name)


class Driver:
    class PortAudioError(Exception):
        pass

    class CallbackStop(Exception):
        pass

    def __init__(self):
        self.opens = []
        self.missing = False
        self.fail_start = False

    def query_hostapis(self):
        return [{"name": "Windows WASAPI", "default_input_device": 0,
                 "default_output_device": -1 if self.missing else 1}]

    def WasapiSettings(self, *, exclusive):
        return exclusive

    def RawOutputStream(self, **kwargs):
        stream = Stream(self, **kwargs)
        self.opens.append(stream)
        return stream

    RawInputStream = RawOutputStream


class Stream:
    def __init__(self, driver, callback, finished_callback=None, **settings):
        self.driver = driver
        self.settings = settings
        self.callback = callback
        self.finished_callback = finished_callback
        self.buffer = bytearray(8)
        self.active = False
        self.aborted = False
        self.closed = False

    def start(self):
        if self.driver.fail_start:
            raise self.driver.PortAudioError()
        self.active = True

    def write_callback(self):
        try:
            self.callback(self.buffer, 4, TIMING, STATUS)
        except self.driver.CallbackStop:
            self.active = False
            self.finished_callback()
        return bytes(self.buffer)

    def abort(self):
        self.aborted = True
        self.active = False

    def close(self):
        self.closed = True
        self.active = False


class PlaybackTests(unittest.IsolatedAsyncioTestCase):
    async def test_stop_flushes_and_fresh_playback_drains(self):
        driver, events = Driver(), Events()
        player = WasapiPlayer(driver, events)
        play = asyncio.create_task(player.play(b"\x01\x01" * 10))
        await asyncio.sleep(0)
        first = driver.opens[0]
        self.assertEqual(first.write_callback(), b"\x01\x01" * 4)
        await asyncio.sleep(0.02)
        await player.stop()
        await play
        self.assertTrue(first.aborted and first.closed)

        play = asyncio.create_task(player.play(b"\x02\x02" * 2))
        await asyncio.sleep(0)
        second = driver.opens[1]
        self.assertEqual(second.write_callback(), b"\x02\x02" * 2 + bytes(4))
        await play
        self.assertTrue(second.closed)
        self.assertFalse(second.aborted)
        self.assertEqual(events.names, ["PLAYBACK_START", "PLAYBACK_STOP",
                                        "PLAYBACK_START", "PLAYBACK_DRAIN"])

    async def test_prepared_playback_reuses_stream_and_notifies_after_dac_onset(self):
        driver, events = Driver(), Events()
        player = WasapiPlayer(driver, events, keep_open=True)
        player.prepare()
        stream, = driver.opens
        seen = []
        output = LocalSpeechOutput(
            SimpleNamespace(render=lambda _: self.fail("Unexpected synthesis")),
            player, prepared={"Включаю": b"\x01\x01" * 6},
        )
        for _ in range(2):
            played = asyncio.create_task(
                output.speak("Включаю", on_start=lambda: seen.append(tuple(events.names))))
            await asyncio.sleep(0)
            stream.write_callback()
            self.assertFalse(played.done())
            stream.write_callback()
            self.assertTrue(await played)
        self.assertEqual([event[-1] for event in seen], ["PLAYBACK_START", "PLAYBACK_START"])
        self.assertEqual(len(driver.opens), 1)
        self.assertFalse(stream.closed)
        await output.close()
        self.assertTrue(stream.closed)

    async def test_unavailable_or_disconnected_output_closes(self):
        driver = Driver()
        player = WasapiPlayer(driver, Events())
        driver.missing = True
        with self.assertRaises(AudioUnavailable):
            await player.play(b"\x01\x01")
        driver.missing = False
        driver.fail_start = True
        with self.assertRaises(AudioUnavailable):
            await player.play(b"\x01\x01")
        self.assertTrue(driver.opens[-1].closed)
        driver.fail_start = False
        play = asyncio.create_task(player.play(b"\x01\x01" * 8))
        await asyncio.sleep(0)
        driver.opens[-1].active = False
        with self.assertRaises(AudioUnavailable):
            await play
        self.assertTrue(driver.opens[-1].closed)

    async def test_cancellation_closes_stream_and_output(self):
        driver = Driver()
        synth = SimpleNamespace(render=lambda _: b"\x01\x01" * 200)
        output = LocalSpeechOutput(synth, WasapiPlayer(driver, Events()))
        task = asyncio.create_task(output.speak("Проверка"))
        async with asyncio.timeout(2):
            while not driver.opens:
                await asyncio.sleep(0.001)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        await output.close()
        self.assertTrue(driver.opens[0].aborted and driver.opens[0].closed)


@unittest.skipUnless(importlib.util.find_spec("scipy"), "requires the S1 speech environment")
class CaptureTests(unittest.IsolatedAsyncioTestCase):
    async def test_default_queue_preserves_audio_during_observed_decoder_stall(self):
        driver = Driver()
        capture = WasapiInput(driver)
        capture.open()
        stream = driver.opens[0]
        buffered_frames = 54  # Over one second of 20 ms callbacks without a consumer.
        pcm = bytes(DEVICE_BLOCK * 2)
        try:
            for _ in range(buffered_frames):
                stream.callback(pcm, DEVICE_BLOCK, TIMING, STATUS)
            async with asyncio.timeout(1):
                for index in range(buffered_frames):
                    frame = await capture.read()
                    self.assertEqual(frame.start, index * SPEECH_BLOCK)
                    self.assertFalse(frame.discontinuity)
        finally:
            capture.close()
        self.assertEqual(capture.capture_stats()["queue_drops"], 0)

    async def test_resample_timestamp_overflow_and_shutdown(self):
        driver = Driver()
        capture = WasapiInput(driver, capacity=2, monotonic=lambda: 42.0)
        capture.open()
        stream = driver.opens[0]
        try:
            self.assertEqual(stream.settings["samplerate"], 48000)
            self.assertFalse(stream.settings["extra_settings"])
            pcm = struct.pack("<h", 510) * DEVICE_BLOCK
            for _ in range(4):
                stream.callback(pcm, DEVICE_BLOCK, TIMING, STATUS)
            first, second = await capture.read(), await capture.read()
            self.assertEqual((first.start, first.end, second.start), (0, SPEECH_BLOCK, SPEECH_BLOCK))
            self.assertAlmostEqual(first.at, 41.98)
            self.assertAlmostEqual(second.at, 42.0)
            self.assertEqual(struct.unpack_from("<h", second.pcm)[0], 510)
            stream.callback(pcm, DEVICE_BLOCK, TIMING, STATUS)
            resumed = await capture.read()
            self.assertEqual(resumed.start, 4 * SPEECH_BLOCK)
            self.assertTrue(resumed.discontinuity)
            self.assertAlmostEqual(resumed.at, 42.06)
            stream.callback(pcm, DEVICE_BLOCK, TIMING,
                            SimpleNamespace(input_overflow=True))
            overrun = await capture.read()
            self.assertTrue(overrun.discontinuity)
            self.assertGreater(overrun.at, resumed.at)
        finally:
            capture.close()
        with self.assertRaises(AudioUnavailable):
            await capture.read()
        self.assertTrue(stream.closed)
        self.assertEqual(capture.capture_stats(), {
            "callbacks": 6,
            "host_overflows": 1,
            "unexpected_blocks": 0,
            "queue_drops": 2,
            "queue_peak_frames": 2,
            "longest_callback_gap_ms": 0.0,
        })

    async def test_unexpected_callback_size_is_recoverable_and_reported(self):
        driver = Driver()
        capture = WasapiInput(driver)
        capture.open()
        stream = driver.opens[0]
        try:
            stream.callback(bytes(DEVICE_BLOCK), DEVICE_BLOCK // 2, TIMING, STATUS)
            stream.callback(bytes(DEVICE_BLOCK * 2), DEVICE_BLOCK, TIMING, STATUS)
            resumed = await capture.read()
            self.assertTrue(resumed.discontinuity)
            self.assertEqual(resumed.start, SPEECH_BLOCK // 2)
        finally:
            capture.close()
        stats = capture.capture_stats()
        self.assertEqual(stats["unexpected_blocks"], 1)
        self.assertEqual(stats["queue_drops"], 0)
        self.assertEqual(stats["host_overflows"], 0)
