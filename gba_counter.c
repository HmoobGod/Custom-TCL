/* Original frame-driven synthetic workload; no saves, BIOS calls, RTC or sound. */
typedef unsigned short u16;
typedef unsigned int u32;
#define DISPCNT (*(volatile u16*)0x04000000)
#define VCOUNT (*(volatile u16*)0x04000006)
#define VRAM ((volatile u16*)0x06000000)
/* 3x5 hexadecimal font, top row occupies the highest three bits. */
static const u16 glyph[16] = {
    0x7b6f,0x2c97,0x73e7,0x73cf,0x5bc9,0x79cf,0x79ef,0x7249,
    0x7bef,0x7bcf,0x2bed,0x6bae,0x7927,0x6b6e,0x79e7,0x79e4
};
static void digit(unsigned pos, unsigned value) {
    u16 bits=glyph[value];
    for(unsigned y=0;y<5;y++) for(unsigned x=0;x<3;x++) {
        u16 c=(bits & (1u<<(14-y*3-x))) ? 0x7fff : 0;
        for(unsigned dy=0;dy<4;dy++) for(unsigned dx=0;dx<4;dx++)
            VRAM[(64+y*4+dy)*240+56+pos*16+x*4+dx]=c;
    }
}
void counter_main(void) {
    DISPCNT=0x0080; /* forced blank while initializing */
    for(unsigned i=0;i<240*160;i++) VRAM[i]=0;
    for(unsigned i=0;i<8;i++) digit(i,0);
    DISPCNT=0x0403; /* BG2 Mode 3 */
    u32 frames=0;
    for(;;) {
        while(VCOUNT>=160) {}
        while(VCOUNT<160) {}
        u32 old=frames++;
        for(unsigned i=0;i<8;i++) {
            unsigned shift=(7-i)*4;
            if(((old^frames)>>shift)&15) digit(i,(frames>>shift)&15);
        }
    }
}
