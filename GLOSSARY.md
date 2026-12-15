# Glossary

## Capture
**Definition**: One completed acquisition by the scope, from arming the sampler to a full screen of samples.
**Aliases to avoid**: frame, sweep, snapshot
**Relationships**: One capture may be delivered in zero, one or several frames.

## Frame
**Definition**: One set of traces delivered to the GUI, whether or not its capture is new.
**Aliases to avoid**: update, refresh
**Relationships**: Each frame shows exactly one capture. The GUI's current fps figure counts frames.

## Capture rate
**Definition**: The number of different captures that reach the GUI per second; the prototype's success figure.
**Aliases to avoid**: fps, frame rate, refresh rate
**Relationships**: Never higher than the frame rate.

## Exchange
**Definition**: One command written to the scope plus the wait until its matching reply is read.
**Aliases to avoid**: round trip, transaction
**Relationships**: A round contains one or more exchanges.

## Round
**Definition**: One turn of the GUI's live loop, which fetches one frame and refreshes one setting.
**Aliases to avoid**: poll, tick
**Relationships**: Each round delivers one frame and today takes at least two exchanges.

## Loop pass
**Definition**: One turn of the firmware's main loop: handle at most one command, read samples, redraw the LCD.
**Aliases to avoid**: draw loop, main-loop iteration
**Relationships**: Today an exchange has to wait for a loop pass to handle its command.

## Stream
**Definition**: Captures sent by the scope as they finish, without the PC asking for each one.
**Aliases to avoid**: push, publish, live feed
**Relationships**: A stream replaces rounds. It may still have gaps in the signal between captures.

## Gapless capture
**Definition**: A continuous recording in which no samples are lost between one buffer and the next.
**Aliases to avoid**: streaming, continuous mode
**Relationships**: Needs a stream, but a stream is not necessarily gapless. Roll mode displays a gapless capture.

## Browser GUI
**Definition**: The Python server and its pages that show and control the scope in a web browser.
**Aliases to avoid**: web version, hosted scope
**Relationships**: "GUI" in the entries above means the browser GUI.
