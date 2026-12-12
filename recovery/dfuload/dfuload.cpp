#include <sys/types.h>
#include <sys/stat.h>
#include <fcntl.h>
#include <unistd.h>
#include <stdio.h>                     
#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <cassert>
#include <ctype.h>
#include <strings.h>
#include <stdint.h>
#include "fat12.h"

//#define dprintf(...)
#define dprintf printf

// The bootloader has a single sector buffer and parses the HEX as it arrives, so it
// needs whole sectors in file order. Any I/O error is fatal: carrying on would leave a gap.
#define SECTOR 512

void read_sector(int fd, uint8_t* buf, off_t ofs)
{
    if (pread(fd, buf, SECTOR, ofs) != SECTOR)
    {
        fprintf(stderr, "\nRead error at %llx, errno=%d\n", (long long)ofs, errno);
        exit(1);
    }
}

void write_sector(int fd, const uint8_t* buf, off_t ofs)
{
    if (pwrite(fd, buf, SECTOR, ofs) != SECTOR)
    {
        fprintf(stderr, "\nWrite error at %llx, errno=%d\n", (long long)ofs, errno);
        exit(1);
    }
}

int root_dir_addr(int fd, struct bpb33* bpb)
{
    uint32_t offset;
    offset = 
	(bpb->bpbBytesPerSec 
	 * (bpb->bpbResSectors + (bpb->bpbFATs * bpb->bpbFATsecs)));

    return offset;
}

void _readdi(int fdi, direntry& dirent, int direntofs, bool verb)
{
    dprintf("Read direntry at %x", direntofs);
    uint8_t sector[SECTOR];
    read_sector(fdi, sector, direntofs - direntofs % SECTOR);
    memcpy(&dirent, sector + direntofs % SECTOR, sizeof(direntry));
    dprintf(" ok\n");
}

void _writedi(int fdi, direntry& dirent, int direntofs)
{
    dprintf("Updating direntry at %x", direntofs);
    uint8_t sector[SECTOR];
    read_sector(fdi, sector, direntofs - direntofs % SECTOR);
    memcpy(sector + direntofs % SECTOR, &dirent, sizeof(direntry));
    write_sector(fdi, sector, direntofs - direntofs % SECTOR);
    dprintf(" ok\n");
}

struct bpb33* check_bootsector(int fd)
{
    struct bootsector33* bootsect;
    struct byte_bpb33* bpb;  /* BIOS parameter block */
    struct bpb33* bpb2;

    unsigned char sector0[512] = {0};
    if (read(fd, sector0, 512) != 512 || errno != 0)
    {
        fprintf(stderr, "Read error!\n");
        return NULL;
    }

    bootsect = (struct bootsector33*)sector0;

    if (bootsect->bsJump[0] == 0xe9 ||
	(bootsect->bsJump[0] == 0xeb && bootsect->bsJump[2] == 0x90)) 
    {
      // Good jump instruction
    } else {
	fprintf(stderr, "illegal boot sector jump inst: %x%x%x\n", 
		bootsect->bsJump[0], bootsect->bsJump[1], 
		bootsect->bsJump[2]); 
        return NULL;
    } 

    dprintf("OemName: %s\n", bootsect->bsOemName);

    if (bootsect->bsBootSectSig0 == BOOTSIG0
	&& bootsect->bsBootSectSig1 == BOOTSIG1)
    {
	//Good boot sector sig;
    } else {
	fprintf(stderr, "Ignoring wrong boot sector signature %02x%02x\n", 
		bootsect->bsBootSectSig0, 
		bootsect->bsBootSectSig1);
    }

    bpb = (struct byte_bpb33*)&(bootsect->bsBPB[0]);

    /* bpb is a byte-based struct, because this data is unaligned.
       This makes it hard to access the multi-byte fields, so we copy
       it to a slightly larger struct that is word-aligned */
    bpb2 = (bpb33*)malloc(sizeof(struct bpb33));

    bpb2->bpbBytesPerSec = getushort(bpb->bpbBytesPerSec);
    bpb2->bpbSecPerClust = bpb->bpbSecPerClust;
    bpb2->bpbResSectors = getushort(bpb->bpbResSectors);
    bpb2->bpbFATs = bpb->bpbFATs;
    bpb2->bpbRootDirEnts = getushort(bpb->bpbRootDirEnts);
    bpb2->bpbSectors = getushort(bpb->bpbSectors);
    bpb2->bpbFATsecs = getushort(bpb->bpbFATsecs);
    bpb2->bpbHiddenSecs = getushort(bpb->bpbHiddenSecs);
    return bpb2;
}

bool checkCompatibility(int fdi, bpb33* bpb)
{
    if (!bpb)
    {
      fprintf(stderr, "Device identification failed\n");
      return false;
    }

    if (bpb->bpbBytesPerSec != 512 || bpb->bpbSecPerClust != 1 || (bpb->bpbSectors != 4096 && bpb->bpbSectors != 1024) )
    {
      fprintf(stderr, "Bytes per sector: %d, sectors per cluster: %d, sectors: %d\n",
        bpb->bpbBytesPerSec, bpb->bpbSecPerClust, bpb->bpbSectors);
      fprintf(stderr, "Incompatible device\n");
      return false;
    }

    int offset = root_dir_addr(fdi, bpb);
    direntry dirent; 
    _readdi(fdi, dirent, offset, false);

    if (memcmp(dirent.deName, "DFU V", 5) == 0)
      return true;
    if (memcmp(dirent.deName, "DFU_V", 5) == 0)
      return true;

    fprintf(stderr, "Unsupported device label: %s\n", dirent.deName);
    return false;
}

void fill_clusters(FILE*fd, int fdi, struct bpb33* bpb)
{
    uint8_t buf[SECTOR] = {0};
    size_t rdl;
    uint32_t total = 0;

    while ((rdl = fread(buf, 1, SECTOR, fd)) > 0)
    {
        dprintf(".");
        fflush(stdout);
        write_sector(fdi, buf, 0xf000 + total);
        total += rdl;
        memset(buf, 0, SECTOR);  // zero padding for the last, partial sector
    }

    dprintf("\nFinished writing %d bytes\n", total);
}

void prepare_dirent(struct direntry *dirent)
{
    dirent->deName[0] = 'A';
    dirent->deName[1] = ' ';
    dirent->deName[2] = ' ';
    dirent->deName[3] = ' ';
    dirent->deName[4] = ' ';
    dirent->deName[5] = ' ';
    dirent->deName[6] = ' ';
    dirent->deName[7] = ' ';
    dirent->deExtension[0] = 'H';
    dirent->deExtension[1] = 'E';
    dirent->deExtension[2] = 'X';

    dirent->deAttributes = ATTR_ARCHIVE;
    putushort(dirent->deStartCluster, 1);
    putulong(dirent->deFileSize, 0);
}

int get_empty_dirent(int direntofs, int fdi, struct bpb33* bpb)
{
    direntry dirent;
    while(1) 
    {
        _readdi(fdi, dirent, direntofs, true);
	if (dirent.deName[0] == SLOT_EMPTY) 
        {
            return direntofs;
	}
	direntofs += sizeof(direntry);
    }
    return 0;
}

int main(int argc, const char * argv[]) 
{
    if (argc < 3)
    {
      printf("Usage:\n");
      printf("\n");
      printf("  sudo ./dfuload /dev/disk2 cp firmware.hex\n");
      return 1;
    }

    const char* path = argv[1];
#ifdef __APPLE__
    // /dev/diskN goes through the buffer cache, which can send sectors out of order
    // (the bootloader then rejects the file as A.ERR). /dev/rdiskN is uncached.
    char raw[64];
    if (strncmp(path, "/dev/disk", 9) == 0)
    {
      snprintf(raw, sizeof(raw), "/dev/r%s", path + 5);
      path = raw;
    }
#endif

    // DS203 disconnects and reconnects in regular intervals on OSX
    printf("Opening: '%s' ...", path);
    int fd = 0;
    for (int i=0; i<50; i++)
    {
      fd = open(path, O_RDWR);
      if (fd>0)
        break;
      printf(".");
      fflush(stdout);
      usleep(50*1000);
    }

    printf("\n");

    if (fd<=0)
    {
      fprintf(stderr, "Failed to open disk '%s', errno:%d\n", path, errno);
      return 1;
    }

    errno = 0;  // a failed open() retry above must not look like a read error below
    bpb33* bpb = check_bootsector(fd);

    if (strcmp(argv[2], "cp") == 0 && argc == 4)
    { 
      if (checkCompatibility(fd, bpb))
      {
        FILE* source = fopen(argv[3], "r");
        if (source == NULL) 
        {
  	  fprintf(stderr, "Can't open file %s for reading\n", argv[3]);
	  exit(1); 
        }

        int direntofs = get_empty_dirent(root_dir_addr(fd, bpb), fd, bpb);
        direntry dirent = {};
	prepare_dirent(&dirent);

	// writing operations
        fill_clusters(source, fd, bpb);
	_writedi(fd, dirent, direntofs);

      fprintf(stderr, "Closing data ");
        fclose(source);
      fprintf(stderr, "Ok\n");
      }
    } else
    {
      fprintf(stderr, "Nothing to do.\n");
    }

      fprintf(stderr, "Closing disk ");
    close(fd);
      fprintf(stderr, "Ok\n");
    free(bpb);

    return 0;
}