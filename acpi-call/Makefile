obj-m := acpi_call.o

KVER ?= $(shell uname -r)
KDIR ?= /lib/modules/$(KVER)/build

default:
	$(MAKE) -C $(KDIR) M=$(CURDIR) modules

clean:
	$(MAKE) -C $(KDIR) M=$(CURDIR) clean

install:
	$(MAKE) -C $(KDIR) M=$(CURDIR) modules_install

load:
	-/sbin/rmmod acpi_call
	/sbin/insmod acpi_call.ko

dkms-add: dkms.conf
	dkms add -m tm2119_acpi_call -v 1.2.2

dkms-build: dkms.conf
	dkms build -m tm2119_acpi_call -v 1.2.2

dkms-install: dkms.conf
	dkms install -m tm2119_acpi_call -v 1.2.2

dkms-remove: dkms.conf
	dkms remove -m tm2119_acpi_call -v 1.2.2 --all

modprobe-install:
	modprobe acpi_call

modprobe-remove:
	modprobe -r acpi_call

dev: modprobe-remove dkms-remove dkms-add dkms-build dkms-install modprobe-install
