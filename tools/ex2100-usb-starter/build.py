# Baut /boot/uImage (Starter) und /boot/uRamdisk (Kernel + Initrd) fuer den WD-USB-Tasten-Boot.
# Aufruf: python3 build.py <Ordner mit originalem uImage und uInitrd> <vorhandener Ausgabeordner>
# Voraussetzung: pip install keystone-engine
import sys,struct,zlib,time
from keystone import Ks,KS_ARCH_ARM,KS_MODE_ARM
src,out=sys.argv[1],sys.argv[2]
def read_uimage(p,typ):
    d=open(p,"rb").read(); h=d[:64]
    m,hc,t,sz,la,ep,dc,os_,ar,ty,co=struct.unpack(">7I4B",h[:32])
    assert m==0x27051956 and ty==typ,(p,hex(m),ty)
    assert zlib.crc32(h[:4]+b"\0\0\0\0"+h[8:])==hc
    b=d[64:64+sz]; assert len(b)==sz and zlib.crc32(b)==dc
    print(p,"ok size",sz,"load",hex(la),"comp",co,"initrd-magic" if typ==3 else "",b[:6].hex()); return b,co
def mk(data,load,ep,ty,co,name):
    h=bytearray(struct.pack(">7I4B32s",0x27051956,0,int(time.time()),len(data),load,ep,zlib.crc32(data),5,2,ty,co,name))
    h[4:8]=struct.pack(">I",zlib.crc32(bytes(h))); return bytes(h)+data
k,_=read_uimage(src+"/uImage",2); r,rco=read_uimage(src+"/uInitrd",3)
BASE=0x09000000
def ldc(reg,v): return f"movw {reg}, #{v&0xffff}\nmovt {reg}, #{v>>16}\n"
def build(msg_off,err1,err2,cmd_off,cmd_words):
    return f"""
 mov r10, r1
 mov r11, r2
 {ldc('r0',BASE+msg_off)}
 bl puts
 {ldc('r4',0xf00040)}
 ldr r0, [r4]
 {ldc('r1',0x31325845)}
 cmp r0, r1
 bne badblob
 ldr r0, [r11, #4]
 {ldc('r1',0x54410001)}
 cmp r0, r1
 bne badatag
 ldr r5, [r4, #4]
 ldr r6, [r4, #8]
 add r7, r4, #16
 add r0, r5, #3
 bic r0, r0, #3
 add r1, r7, r0
 {ldc('r2',0x0A000000)}
 add r3, r6, #3
 bic r3, r3, #3
 bl copy
 mov r1, r7
 {ldc('r2',0x8000)}
 add r3, r5, #3
 bic r3, r3, #3
 bl copy
 {ldc('r8',0x09100000)}
 mov r1, r11
tags:
 ldr r3, [r1]
 cmp r3, #0
 beq tagsdone
 ldr r0, [r1, #4]
 {ldc('r2',0x54410009)}
 cmp r0, r2
 beq skip
 {ldc('r2',0x54420005)}
 cmp r0, r2
 beq skip
 {ldc('r2',0x54410005)}
 cmp r0, r2
 beq skip
 lsl r3, r3, #2
 mov r2, r8
 add r8, r8, r3
 bl copy
 b tags
skip:
 add r1, r1, r3, lsl #2
 b tags
tagsdone:
 mov r0, #4
 str r0, [r8], #4
 {ldc('r0',0x54420005)}
 str r0, [r8], #4
 {ldc('r0',0x0A000000)}
 str r0, [r8], #4
 str r6, [r8], #4
 mov r0, #{cmd_words+2}
 str r0, [r8], #4
 {ldc('r0',0x54410009)}
 str r0, [r8], #4
 {ldc('r1',BASE+cmd_off)}
 mov r2, r8
 mov r3, #{cmd_words*4}
 add r8, r8, r3
 bl copy
 mov r0, #0
 str r0, [r8], #4
 str r0, [r8], #4
 {ldc('r1',0x09100000)}
 mov r2, r11
 sub r3, r8, r1
 bl copy
 dsb
 mov r0, #0
 mcr p15, 0, r0, c7, c5, 0
 dsb
 isb
 mov r1, r10
 mov r2, r11
 {ldc('r3',0x8000)}
 bx r3
copy:
 cmp r3, #0
 bxeq lr
 ldr r0, [r1], #4
 str r0, [r2], #4
 subs r3, r3, #4
 b copy
badblob:
 {ldc('r0',BASE+err1)}
 bl puts
 b .
badatag:
 {ldc('r0',BASE+err2)}
 bl puts
 b .
puts:
 {ldc('r2',0xf1012000)}
p1:
 ldrb r1, [r0], #1
 cmp r1, #0
 bxeq lr
p2:
 ldr r3, [r2, #0x14]
 tst r3, #0x20
 beq p2
 str r1, [r2]
 b p1
"""
ks=Ks(KS_ARCH_ARM,KS_MODE_ARM)
cmd=b"console=ttyS0,115200 root=LABEL=debian rootwait\0"; cmd+=b"\0"*(-len(cmd)%4)
msgs=[b"\r\nEX2100 USB-Starter: starte Debian...\r\n\0",b"\r\nStarter: uRamdisk passt nicht\r\n\0",b"\r\nStarter: keine ATAGS von U-Boot\r\n\0"]
S=0x400
offs=[];data=b""
for m in msgs+[cmd]:
    offs.append(S+len(data)); data+=m+b"\0"*(-len(m)%4)
code,_=ks.asm(build(offs[0],offs[1],offs[2],offs[3],len(cmd)//4),BASE)
code=bytes(code); assert len(code)<S
shim=code+b"\0"*(S-len(code))+data
kp=k+b"\0"*(-len(k)%4)
blob=struct.pack("<4I",0x31325845,len(k),len(r),0)+kp+r
ui=mk(shim,BASE,BASE,2,0,b"EX2100-Starter")
ur=mk(blob,0,0,3,rco,b"EX2100-Debian")
open(out+"/uImage","wb").write(ui); open(out+"/uRamdisk","wb").write(ur)
print("uImage",len(ui),"uRamdisk",len(ur))

