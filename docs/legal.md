# Legal information

[User guide](guide/README.md) · [Dashboard cards](guide/README.md#dashboard) · [Help](guide/troubleshooting.md)

This repository is an independent community project for local Home Assistant
use with compatible MENNEKES AMTRON wallboxes.

## License

The project code and project documentation are released under the Apache
License, Version 2.0. See [../LICENSE](../LICENSE) and [../NOTICE](../NOTICE).

The Apache License, Version 2.0 applies only to files that are part of this
repository. It does not grant rights to MENNEKES firmware, documentation,
applications, protocols or trademarks, or to third-party projects.

## Trademark notice

MENNEKES, AMTRON, Home Assistant, HACS, Nabu Casa, BMW, BavarianData,
Waveshare, Tibber, Modbus and other
referenced names are trademarks or names of their respective owners. They are
used only for compatibility, attribution, and descriptive reference. Modbus is
a registered trademark of Schneider Electric USA, Inc., licensed to the Modbus
Organization, Inc.

This project is not affiliated with, endorsed by, sponsored by, or certified
by MENNEKES Elektrotechnik GmbH & Co. KG, Home Assistant, Nabu Casa, HACS, or
the referenced community projects.

## Manufacturer documents and software

Get the installation instructions for your model directly from MENNEKES.
The integration does not include manufacturer manuals, firmware or configuration tools.

## Project-owned generic artwork

The plug and lightning bolt are original artwork for this project.
They are independent of the manufacturers’ logos and product images.

## Software licenses

The integration uses pymodbus under the BSD-3-Clause license.
The optional LAN-adapter login uses PyCA cryptography, which Home Assistant
provides as one of its own dependencies, under
[Apache-2.0 OR BSD-3-Clause](https://github.com/pyca/cryptography/blob/main/LICENSE).

## Service image contents

The catalogs distribute project source and build
instructions. Supervisor or the standalone operator downloads the official
Python slim Bookworm base by digest and the Python wheels by version and hash.
Docker and PyPI can see the requesting IP address. Normal operation does not
require those downloads.

The locally built image includes CPython, Debian packages (including GPL
and LGPL components), and the distributions in `requirements-service.txt`.
Debian notices are under `/usr/share/doc/<package>/copyright`. Python notices
are in the installed distribution metadata. The [supplemental notices](../modbus_service/THIRD_PARTY_NOTICES.txt)
include the full pySerial 3.5 BSD license omitted by its wheel.
aiohttp includes MIT-licensed llhttp alongside Apache-2.0 code. cryptography
includes OpenSSL and Rust components documented in its bundled SBOMs.
The project license, notice and supplemental notices are in `/app`.

The supplemental file lists every locked Python distribution and its license.
Anyone redistributing a built image must review that specific
build and provide notices and corresponding source where required.

## Optional Waveshare adapter support

The project distributes no Waveshare software, firmware or captured device data.
The implementation uses the [Waveshare adapter documentation](https://www.waveshare.com/wiki/RS485_TO_POE_ETH_(B))
and protocol references supplied by Waveshare support.
The repository does not include the supplied guide or example script.

## Network tariffs

Users enter their own tariff values. The operator's original price sheet
remains authoritative. The repository does not distribute price sheets or tariff databases.
