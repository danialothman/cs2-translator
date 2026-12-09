# Changelog

All notable changes to this project are listed here. The project follows [Semantic Versioning](https://semver.org/). release-please writes new entries from [Conventional Commits](https://www.conventionalcommits.org/); do not edit released entries by hand.

## [2.2.1](https://github.com/danialothman/cs2-translator/compare/v2.2.0...v2.2.1) (2026-12-09)


### Bug Fixes

* drop fewer real lines when the transcript comes and goes ([85f036b](https://github.com/danialothman/cs2-translator/commit/85f036bd7e4f08906e32f3b7633c6edd5ca5633e))

## [2.2.0](https://github.com/danialothman/cs2-translator/compare/v2.1.0...v2.2.0) (2026-12-09)


### Features

* add "watch behind" to the callouts ([e77e0f0](https://github.com/danialothman/cs2-translator/commit/e77e0f01594fb9fd647cebb22e914a1e147b9728))
* hide and show the callouts with a click ([59449fe](https://github.com/danialothman/cs2-translator/commit/59449fe5f7447eab7a11cb031ecc0fd5a70a804d))
* show callouts to say back in a teammate's language ([3ee1620](https://github.com/danialothman/cs2-translator/commit/3ee16200d75eed9a1f6c3bcf6a9de1acebac87a8))


### Bug Fixes

* decide a caption with no transcript before the next one starts ([7816fad](https://github.com/danialothman/cs2-translator/commit/7816fadf796633ba2b008f39a8a4b05eedca2a21))
* do not show the wrong language's callouts ([3a36743](https://github.com/danialothman/cs2-translator/commit/3a36743840270cb6593930ba89900c5a255e58c5))
* end a stall on fresh transcript and wait for a trailing one in it ([ba920c3](https://github.com/danialothman/cs2-translator/commit/ba920c36bb76b5932198fb13f1a7310baf3d1b73))
* keep captioning when the source transcript stalls ([2b2d1db](https://github.com/danialothman/cs2-translator/commit/2b2d1dbd64d3f77ba49a5991d354d358685414f7))
* **overlay:** give the Callouts label its own row ([88e51e9](https://github.com/danialothman/cs2-translator/commit/88e51e947440bbb77f23dec3691f7a12d3b5707a))
* tell a stalled transcript from an invented line ([953b49c](https://github.com/danialothman/cs2-translator/commit/953b49cf5ef57fdfe84a23a178a22d5a2151b312))

## [2.1.0](https://github.com/danialothman/cs2-translator/compare/v2.0.0...v2.1.0) (2026-12-05)


### Features

* **overlay:** fade captions in and out ([8bf8003](https://github.com/danialothman/cs2-translator/commit/8bf80035d38760cd2d4b20a087c32fc81ea1f037))
* **overlay:** show when speech is heard but not captioned ([cf9cf39](https://github.com/danialothman/cs2-translator/commit/cf9cf395a479ded9efd2cce764319e3fb4897bcb))


### Bug Fixes

* do not caption the end of a transcript twice ([00d5a0a](https://github.com/danialothman/cs2-translator/commit/00d5a0a58258d18094427fe32064587c88ee31da))
* keep English captions off the overlay while they are spoken ([0d6fd43](https://github.com/danialothman/cs2-translator/commit/0d6fd43573d55881e04435d4d8058535dd67fb77))
* log English speech that the model sends no translation for ([385bd1f](https://github.com/danialothman/cs2-translator/commit/385bd1f3d12c3cb630dba4c863d5bfe0dc1474b0))
* **overlay:** keep the speech mark when speech resumes as it fades ([0cb6f4c](https://github.com/danialothman/cs2-translator/commit/0cb6f4cac7659f7a9f2d6f12166e72b15806a611))
* send a new line to the text model after an unfinished one ([f1096c4](https://github.com/danialothman/cs2-translator/commit/f1096c40f189120bf11f91d5dce159bdf084460e))

## [2.0.0](https://github.com/danialothman/cs2-translator/compare/v1.0.0...v2.0.0) (2026-12-05)


### ⚠ BREAKING CHANGES

* translation now costs $0.034 per minute while it is running, silence included (about $2 per hour), up from $0.006 per minute of audio. The Buffer Duration and Skip English settings are removed: the model takes audio continuously, and the app drops English by itself.

### Features

* **evals:** add a loopback recorder for real-match clips ([cf7285a](https://github.com/danialothman/cs2-translator/commit/cf7285a8b03daa5eb4783fd57f5138350182dc78))
* **evals:** add a loopback recorder for real-match clips ([c6fbc27](https://github.com/danialothman/cs2-translator/commit/c6fbc271352a2477a99dccd8e577fb8f9196f205))
* **evals:** add live eval harness, clip set and baseline ([a73c404](https://github.com/danialothman/cs2-translator/commit/a73c404d6305cf2da210647d15c1e2757e7b3edd))
* **evals:** draft transcripts and a review page for labelling match recordings ([a563765](https://github.com/danialothman/cs2-translator/commit/a5637659f3dca0040237cd8c952aee8f41992e4d))
* **evals:** extract voice chat from CS2 demos ([d60a70b](https://github.com/danialothman/cs2-translator/commit/d60a70bf46e445c234f949ae2fa5868e54f97b2c))
* **evals:** extract voice chat from CS2 demos ([8ba31fa](https://github.com/danialothman/cs2-translator/commit/8ba31fa00475f08ab46737bdabf41b6b5aa7782e))
* **overlay:** remove the title bar for a borderless caption box ([7a46980](https://github.com/danialothman/cs2-translator/commit/7a46980f1e6f0d45243cd3b30f41e910a34bed76))
* **overlay:** remove the title bar for a borderless caption box ([18ca242](https://github.com/danialothman/cs2-translator/commit/18ca24207f2cf5e93d151b1bd76f225bf60526c6))
* show app version and automate releases with release-please ([b416370](https://github.com/danialothman/cs2-translator/commit/b416370b0b80b80be48d1768f758c71b13d83dcd))
* translate with OpenAI's realtime model instead of whisper-1 ([5b61fb2](https://github.com/danialothman/cs2-translator/commit/5b61fb2c14fea6b6e6548f66faddc49ff6d58c6a)), closes [#17](https://github.com/danialothman/cs2-translator/issues/17)


### Bug Fixes

* harden the realtime engine after review ([d3aabf9](https://github.com/danialothman/cs2-translator/commit/d3aabf9eecd50016fd0d75958818d922f4e4b4d6)), closes [#17](https://github.com/danialothman/cs2-translator/issues/17)
* **translator:** drop punctuation-only captions ([44f6071](https://github.com/danialothman/cs2-translator/commit/44f6071e44983a2229e5e43ebd8198c786d7e1c1))

## 1.0.0 (2026-04-11)

First release: Windows .exe with WASAPI loopback capture, Whisper API translation and the caption overlay. See the [v1.0.0 release](https://github.com/danialothman/cs2-translator/releases/tag/v1.0.0).
