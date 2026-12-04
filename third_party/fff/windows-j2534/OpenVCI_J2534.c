/*
 * OpenVCI J2534 Pass-Thru DLL – Windows side of the openvci translator.
 *
 * This DLL implements the SAE J2534-1 API by forwarding every call as a
 * JSON line to the openvci daemon (default tcp://127.0.0.1:55555), which
 * performs the actual work on the ELM327 adapter.
 *
 * STATUS: functional scaffold – compiles against the J2534-1 surface, but
 * has NOT been validated on a real Windows/OEM-software setup yet.
 * Build & registration instructions: see windows-j2534/README.md
 *
 * Copyright (c) 2026 openvci – MIT license.
 */

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <winsock2.h>
#include <ws2tcpip.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* ------------------------------------------------------------------ */
/* SAE J2534-1 API surface                                            */
/* ------------------------------------------------------------------ */

#define PASSTHRU_MSG_DATA_SIZE 4128

typedef struct {
    unsigned long ProtocolID;
    unsigned long RxStatus;
    unsigned long TxFlags;
    unsigned long Timestamp;
    unsigned long DataSize;
    unsigned long ExtraDataIndex;
    unsigned char Data[PASSTHRU_MSG_DATA_SIZE];
} PASSTHRU_MSG, *P_PASSTHRU_MSG;

typedef struct {
    unsigned long Parameter;
    unsigned long Value;
} SCONFIG, *P_SCONFIG;

typedef struct {
    unsigned long NumOfParams;
    P_SCONFIG pConfig;
} SCONFIG_INPUT, *P_SCONFIG_INPUT;

/* protocol IDs */
#define J1850VPW          0x00000001
#define J1850PWM          0x00000002
#define ISO9141           0x00000003
#define ISO14230          0x00000004
#define ISO15765          0x00000005
#define SCI_A_ENGINE      0x00000006
#define SCI_B_ENGINE      0x00000007
#define ISO11898          0x00000008   /* J2534-2 raw CAN on many devices */

/* flags */
#define CAN_29BIT_ID             0x00000100
#define CAN_ID_BOTH              0x00000800
#define ISO15765_ADDR_TYPE       0x00000080
#define ISO15765_FRAME_PAD       0x00000200

/* RxStatus */
#define RX_29BIT_ID              0x00000100
#define TX_DONE                  0x00000200
#define TX_NO_RESPONSE           0x00000400

/* filter types */
#define PASS_FILTER              0
#define BLOCK_FILTER              1
#define FLOW_CONTROL_FILTER      2

/* ioctl IDs */
#define IOCTL_GET_CONFIG                  0x01
#define IOCTL_SET_CONFIG                  0x02
#define IOCTL_READ_VBATT                  0x04
#define IOCTL_FIVE_BAUD_INIT              0x05
#define IOCTL_FAST_INIT                   0x06
#define IOCTL_CLEAR_TX_BUFFER             0x07
#define IOCTL_CLEAR_RX_BUFFER             0x08
#define IOCTL_CLEAR_PERIODIC_MSGS         0x09
#define IOCTL_CLEAR_MSG_FILTERS           0x0A
#define IOCTL_CLEAR_FUNCT_MSG_LOOKUP_TABLE 0x0B
#define IOCTL_DELETE_FROM_FUNCT_MSG_LOOKUP_TABLE 0x0C
#define IOCTL_READ_PROG_VOLTAGE           0x0E

#define DATA_RATE        0x01
#define LOOPBACK         0x03
#define NODE_FLAGS       0x04
#define NODE_ADDRESS     0x05
#define PPS_BIT          0x06

/* error codes (SAE J2534-1 §5) */
#define STATUS_NOERROR               0x00
#define ERR_NOT_SUPPORTED            0x01
#define ERR_INVALID_CHANNEL_ID       0x02
#define ERR_INVALID_PROTOCOL_ID      0x03
#define ERR_NULL_PARAMETER           0x04
#define ERR_INVALID_IOCTL_VALUE      0x05
#define ERR_INVALID_FLAGS            0x06
#define ERR_FAILED                   0x07
#define ERR_DEVICE_NOT_CONNECTED     0x08
#define ERR_TIMEOUT                  0x09
#define ERR_INVALID_MSG              0x0A
#define ERR_INVALID_TIME_INTERVAL    0x0B
#define ERR_EXCEEDED_LIMIT           0x0C
#define ERR_INVALID_MSG_ID           0x0D
#define ERR_DEVICE_IN_USE            0x0E
#define ERR_INVALID_IOCTL_ID         0x0F
#define ERR_BUFFER_EMPTY             0x10
#define ERR_BUFFER_FULL              0x11
#define ERR_BUFFER_OVERFLOW          0x12
#define ERR_PIN_INVALID              0x13
#define ERR_CHANNEL_IN_USE           0x14
#define ERR_MSG_PROTOCOL_ID          0x15
#define ERR_INVALID_FILTER_ID        0x16
#define ERR_NO_FLOW_CONTROL          0x17
#define ERR_NOT_UNIQUE               0x18
#define ERR_INVALID_BAUDRATE         0x19
#define ERR_INVALID_DEVICE_ID        0x1A

/* ------------------------------------------------------------------ */
/* Link to the openvci daemon                                         */
/* ------------------------------------------------------------------ */

#define OPENVCI_HOST_DEFAULT "127.0.0.1"
#define OPENVCI_PORT_DEFAULT 55555

static SOCKET g_sock = INVALID_SOCKET;
static CRITICAL_SECTION g_lock;
static int g_wsastarted = 0;
static unsigned g_req_id = 0;
static char g_last_error[256] = "Kein Fehler";

#define RESP_MAX (2 * 1024 * 1024)

static void set_last_error(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(g_last_error, sizeof(g_last_error), fmt, ap);
    va_end(ap);
}

/* one JSON-line request -> one JSON-line response (thread-safe) */
static int ovci_call(const char *request, char *resp, size_t resp_len)
{
    int rc = ERR_FAILED;
    EnterCriticalSection(&g_lock);
    if (g_sock == INVALID_SOCKET &&
        WSAStartup(MAKEWORD(2, 2), NULL) == 0)
        g_wsastarted = 1;
    if (g_sock == INVALID_SOCKET) {
        struct sockaddr_in sa;
        const char *host = getenv("OPENVCI_HOST");
        int port = OPENVCI_PORT_DEFAULT;
        const char *p = getenv("OPENVCI_PORT");
        if (p) port = atoi(p);
        g_sock = socket(AF_INET, SOCK_STREAM, 0);
        memset(&sa, 0, sizeof(sa));
        sa.sin_family = AF_INET;
        sa.sin_port = htons((u_short)port);
        inet_pton(AF_INET, host ? host : OPENVCI_HOST_DEFAULT, &sa.sin_addr);
        if (connect(g_sock, (struct sockaddr *)&sa, sizeof(sa)) != 0) {
            set_last_error("openvci-Daemon nicht erreichbar "
                           "(ist 'openvci serve' gestartet?)");
            g_sock = INVALID_SOCKET;
            goto out;
        }
    }
    {
        int len = (int)strlen(request);
        if (send(g_sock, request, len, 0) != len) goto connfail;
        /* read one line */
        {
            size_t used = 0;
            int done = 0;
            while (!done && used < resp_len - 1) {
                int n = recv(g_sock, resp + used, (int)(resp_len - 1 - used), 0);
                if (n <= 0) goto connfail;
                used += (size_t)n;
                resp[used] = 0;
                if (strchr(resp + used - n, '\n')) done = 1;
            }
            if (!done) goto connfail;
            *strchr(resp, '\n') = 0;
            rc = 0;
        }
    }
    goto out;
connfail:
    set_last_error("Verbindung zum openvci-Daemon verloren");
    closesocket(g_sock);
    g_sock = INVALID_SOCKET;
out:
    LeaveCriticalSection(&g_lock);
    return rc;
}

/* --- tiny JSON helpers (response side) ---------------------------- */

static int json_int(const char *json, const char *key, long *out)
{
    char pat[64];
    const char *p;
    snprintf(pat, sizeof(pat), "\"%s\":", key);
    p = strstr(json, pat);
    if (!p) return -1;
    *out = strtol(p + strlen(pat), NULL, 10);
    return 0;
}

/* extract hex string value of "data":"<hex>" into bytes */
static int json_hex(const char *json, const char *key,
                    unsigned char *out, size_t out_max)
{
    char pat[64];
    const char *p, *q;
    size_t n = 0;
    snprintf(pat, sizeof(pat), "\"%s\":\"", key);
    p = strstr(json, pat);
    if (!p) return -1;
    p += strlen(pat);
    q = p;
    while (q[0] && ((q - p) < 2 * (long)out_max) && q[0] != '"') {
        unsigned v;
        if (q[1] == '"') break;
        if (sscanf(q, "%2x", &v) != 1) break;
        if (n >= out_max) break;
        out[n++] = (unsigned char)v;
        q += 2;
    }
    return (int)n;
}

/* --- request helpers ---------------------------------------------- */

static void hex_to_str(const unsigned char *data, unsigned long size,
                       char *out, size_t out_max)
{
    size_t i, pos = 0;
    for (i = 0; i < size && pos + 3 < out_max; i++)
        pos += (size_t)snprintf(out + pos, out_max - pos, "%02X", data[i]);
    out[pos] = 0;
}

/* ------------------------------------------------------------------ */
/* Exported J2534-1 API                                                */
/* ------------------------------------------------------------------ */

__declspec(dllexport) long PassThruOpen(const void *pName,
                                        unsigned long *pDeviceID)
{
    char resp[4096], req[256];
    long err;
    if (!pDeviceID) return ERR_NULL_PARAMETER;
    snprintf(req, sizeof(req), "{\"id\":%u,\"op\":\"Open\",\"name\":\"%s\"}\n",
             ++g_req_id, pName ? (const char *)pName : "openvci");
    if (ovci_call(req, resp, sizeof(resp))) return ERR_DEVICE_NOT_CONNECTED;
    json_int(resp, "err", &err);
    *pDeviceID = 1;
    return (long)err;
}

__declspec(dllexport) long PassThruClose(unsigned long DeviceID)
{
    char resp[4096], req[128];
    long err;
    snprintf(req, sizeof(req), "{\"id\":%u,\"op\":\"Close\"}\n", ++g_req_id);
    if (ovci_call(req, resp, sizeof(resp))) return ERR_DEVICE_NOT_CONNECTED;
    json_int(resp, "err", &err);
    return (long)err;
}

__declspec(dllexport) long PassThruConnect(unsigned long DeviceID,
                                           unsigned long ProtocolID,
                                           unsigned long Flags,
                                           unsigned long BaudRate,
                                           unsigned long *pChannelID)
{
    char resp[4096], req[512];
    long err;
    if (!pChannelID) return ERR_NULL_PARAMETER;
    snprintf(req, sizeof(req),
             "{\"id\":%u,\"op\":\"Connect\",\"protocolId\":%lu,"
             "\"flags\":%lu,\"baud\":%lu}\n",
             ++g_req_id, ProtocolID, Flags, BaudRate);
    if (ovci_call(req, resp, sizeof(resp))) return ERR_DEVICE_NOT_CONNECTED;
    json_int(resp, "err", &err);
    if (err) return (long)err;
    json_int(resp, "channelId", &err);
    *pChannelID = (unsigned long)err;
    return STATUS_NOERROR;
}

__declspec(dllexport) long PassThruDisconnect(unsigned long ChannelID)
{
    char resp[4096], req[128];
    long err;
    snprintf(req, sizeof(req),
             "{\"id\":%u,\"op\":\"Disconnect\",\"channelId\":%lu}\n",
             ++g_req_id, ChannelID);
    if (ovci_call(req, resp, sizeof(resp))) return ERR_DEVICE_NOT_CONNECTED;
    json_int(resp, "err", &err);
    return (long)err;
}

__declspec(dllexport) long PassThruReadMsgs(unsigned long ChannelID,
                                           PASSTHRU_MSG *pMsg,
                                           unsigned long *pNumMsgs,
                                           unsigned long Timeout)
{
    char resp[512 * 1024], req[256];
    long err, n = 0;
    unsigned long want;
    char *cursor;
    if (!pMsg || !pNumMsgs) return ERR_NULL_PARAMETER;
    want = *pNumMsgs ? *pNumMsgs : 1;
    snprintf(req, sizeof(req),
             "{\"id\":%u,\"op\":\"ReadMsgs\",\"channelId\":%lu,"
             "\"timeoutMs\":%lu,\"numMsgs\":%lu}\n",
             ++g_req_id, ChannelID, Timeout, want);
    if (ovci_call(req, resp, sizeof(resp))) return ERR_DEVICE_NOT_CONNECTED;
    json_int(resp, "err", &err);
    if (err == 0x10 /* BUFFER_EMPTY */) { *pNumMsgs = 0; return (long)err; }
    if (err && err != 0x09 /* TIMEOUT */) return (long)err;

    cursor = resp;
    while ((cursor = strstr(cursor, "{\"protocolId\")) != NULL && n < (long)want) {
        int got = json_hex(cursor, "data", pMsg[n].Data,
                           PASSTHRU_MSG_DATA_SIZE);
        long ts = 0;
        if (got > 0) {
            pMsg[n].DataSize = (unsigned long)got;
            json_int(cursor, "timestamp", &ts);
            pMsg[n].Timestamp = (unsigned long)ts;
            json_int(cursor, "protocolId", (long *)&pMsg[n].ProtocolID);
            json_int(cursor, "rxStatus", (long *)&pMsg[n].RxStatus);
            n++;
        }
        cursor += 12;
    }
    *pNumMsgs = (unsigned long)n;
    return STATUS_NOERROR;
}

__declspec(dllexport) long PassThruWriteMsgs(unsigned long ChannelID,
                                            PASSTHRU_MSG *pMsg,
                                            unsigned long *pNumMsgs,
                                            unsigned long Timeout)
{
    char resp[4096], req[8192];
    long err;
    unsigned long i;
    char hex[2 * PASSTHRU_MSG_DATA_SIZE + 8];
    if (!pMsg || !pNumMsgs || *pNumMsgs == 0) return ERR_NULL_PARAMETER;
    snprintf(req, sizeof(req),
             "{\"id\":%u,\"op\":\"WriteMsgs\",\"channelId\":%lu,\"msgs\":[",
             ++g_req_id, ChannelID);
    for (i = 0; i < *pNumMsgs; i++) {
        hex_to_str(pMsg[i].Data, pMsg[i].DataSize, hex, sizeof(hex));
        snprintf(req + strlen(req), sizeof(req) - strlen(req),
                "%s{\"data\":\"%s\",\"txFlags\":%lu}",
                i ? "," : "", hex, pMsg[i].TxFlags);
    }
    snprintf(req + strlen(req), sizeof(req) - strlen(req), "]}\n");
    if (ovci_call(req, resp, sizeof(resp))) return ERR_DEVICE_NOT_CONNECTED;
    json_int(resp, "err", &err);
    if (json_int(resp, "numMsgs", &err) == 0) *pNumMsgs = (unsigned long)err;
    return err ? (long)err : STATUS_NOERROR;
}

static long filter_op(unsigned long ChannelID, const char *op,
                      unsigned long FilterType,
                      const PASSTHRU_MSG *pMask,
                      const PASSTHRU_MSG *pPattern,
                      const PASSTHRU_MSG *pFlow,
                      unsigned long *pMsgID)
{
    char resp[4096];
    char req[6144];
    char hex[2 * PASSTHRU_MSG_DATA_SIZE + 8];
    long err;
    char mask_hex[32] = "", pat_hex[32] = "", flow_hex[48] = "";

    if (pMask) {
        hex_to_str(pMask->Data, pMask->DataSize, hex, sizeof(hex));
        snprintf(mask_hex, sizeof(mask_hex), ",\"maskMsg\":{\"data\":\"%s\"}", hex);
    }
    if (pPattern) {
        hex_to_str(pPattern->Data, pPattern->DataSize, hex, sizeof(hex));
        snprintf(pat_hex, sizeof(pat_hex), ",\"patternMsg\":{\"data\":\"%s\"}", hex);
    }
    if (pFlow) {
        hex_to_str(pFlow->Data, pFlow->DataSize, hex, sizeof(hex));
        snprintf(flow_hex, sizeof(flow_hex), ",\"flowControlMsg\":{\"data\":\"%s\"}", hex);
    }
    snprintf(req, sizeof(req),
             "{\"id\":%u,\"op\":\"%s\",\"channelId\":%lu,"
             "\"filterType\":%lu%s%s%s}\n",
             ++g_req_id, op, ChannelID, FilterType,
             mask_hex, pat_hex, flow_hex);
    if (ovci_call(req, resp, sizeof(resp))) return ERR_DEVICE_NOT_CONNECTED;
    json_int(resp, "err", &err);
    if (err) return (long)err;
    if (pMsgID) {
        long fid = 0;
        json_int(resp, "filterId", &fid);
        *pMsgID = (unsigned long)fid;
    }
    return STATUS_NOERROR;
}

__declspec(dllexport) long PassThruStartMsgFilter(
        unsigned long ChannelID, unsigned long FilterType,
        const PASSTHRU_MSG *pMask, const PASSTHRU_MSG *pPattern,
        const PASSTHRU_MSG *pFlow, unsigned long *pMsgID)
{
    return filter_op(ChannelID, "StartMsgFilter", FilterType,
                     pMask, pPattern, pFlow, pMsgID);
}

__declspec(dllexport) long PassThruStopMsgFilter(unsigned long ChannelID,
                                                 unsigned long MsgID)
{
    char resp[4096], req[256];
    long err;
    snprintf(req, sizeof(req),
             "{\"id\":%u,\"op\":\"StopMsgFilter\",\"channelId\":%lu,"
             "\"filterId\":%lu}\n", ++g_req_id, ChannelID, MsgID);
    if (ovci_call(req, resp, sizeof(resp))) return ERR_DEVICE_NOT_CONNECTED;
    json_int(resp, "err", &err);
    return (long)err;
}

__declspec(dllexport) long PassThruIoctl(unsigned long Handle,
                                         unsigned long IoctlID,
                                         void *pInput, void *pOutput)
{
    char resp[4096], req[1024];
    long err;
    SCONFIG_INPUT *sci;
    switch (IoctlID) {
    case IOCTL_READ_VBATT:
        snprintf(req, sizeof(req),
                 "{\"id\":%u,\"op\":\"Ioctl\",\"ioctlId\":%lu,"
                 "\"channelId\":%lu}\n", ++g_req_id, IoctlID, Handle);
        if (ovci_call(req, resp, sizeof(resp))) return ERR_DEVICE_NOT_CONNECTED;
        json_int(resp, "err", &err);
        if (err) return (long)err;
        {
            long mv = 0;
            json_int(resp, "voltage", &mv);
            if (pOutput) *(unsigned long *)pOutput = (unsigned long)(mv * 1000);
        }
        return STATUS_NOERROR;
    case IOCTL_GET_CONFIG:
        sci = (SCONFIG_INPUT *)pInput;
        snprintf(req, sizeof(req),
                 "{\"id\":%u,\"op\":\"Ioctl\",\"ioctlId\":%u,"
                 "\"channelId\":%lu,\"input\":{\"configIds\":[%lu]}}\n",
                 ++g_req_id, IOCTL_GET_CONFIG, Handle,
                 sci && sci->pConfig ? sci->pConfig[0].Parameter : 0);
        if (ovci_call(req, resp, sizeof(resp))) return ERR_DEVICE_NOT_CONNECTED;
        json_int(resp, "err", &err);
        if (err) return (long)err;
        /* value extraction from "config":{"<id>":value} */
        if (sci && sci->pConfig) {
            char key[32];
            long val = 0;
            snprintf(key, sizeof(key), "\"%lu\"", sci->pConfig[0].Parameter);
            if (strstr(resp, key)) {
                const char *p = strstr(resp, key) + strlen(key) + 1;
                val = strtol(p, NULL, 10);
            }
            sci->pConfig[0].Value = (unsigned long)val;
        }
        return STATUS_NOERROR;
    case IOCTL_SET_CONFIG:
    case IOCTL_CLEAR_TX_BUFFER: case IOCTL_CLEAR_RX_BUFFER:
    case IOCTL_CLEAR_PERIODIC_MSGS: case IOCTL_CLEAR_MSG_FILTERS:
    case IOCTL_CLEAR_FUNCT_MSG_LOOKUP_TABLE:
    case IOCTL_DELETE_FROM_FUNCT_MSG_LOOKUP_TABLE:
        snprintf(req, sizeof(req),
                 "{\"id\":%u,\"op\":\"Ioctl\",\"ioctlId\":%lu,"
                 "\"channelId\":%lu}\n", ++g_req_id, IoctlID, Handle);
        if (ovci_call(req, resp, sizeof(resp))) return ERR_DEVICE_NOT_CONNECTED;
        json_int(resp, "err", &err);
        return (long)err;
    case IOCTL_FIVE_BAUD_INIT:
    case IOCTL_FAST_INIT:
        snprintf(req, sizeof(req),
                 "{\"id\":%u,\"op\":\"Ioctl\",\"ioctlId\":%lu,"
                 "\"channelId\":%lu,\"input\":{\"targetAddress\":1}}\n",
                 ++g_req_id, IoctlID, Handle);
        if (ovci_call(req, resp, sizeof(resp))) return ERR_DEVICE_NOT_CONNECTED;
        json_int(resp, "err", &err);
        return (long)err;
    case IOCTL_READ_PROG_VOLTAGE:
        if (pOutput) *(unsigned long *)pOutput = 0;
        return STATUS_NOERROR;
    default:
        return ERR_INVALID_IOCTL_ID;
    }
}

__declspec(dllexport) long PassThruReadVersion(unsigned long DeviceID,
                                              char *pFirmwareVersion,
                                              char *pDllVersion,
                                              char *pApiVersion)
{
    char resp[4096], req[128];
    long err;
    snprintf(req, sizeof(req),
             "{\"id\":%u,\"op\":\"ReadVersion\"}\n", ++g_req_id);
    if (ovci_call(req, resp, sizeof(resp))) return ERR_DEVICE_NOT_CONNECTED;
    json_int(resp, "err", &err);
    if (err) return (long)err;
    /* crude string extraction; replace with a real parser if needed */
    if (pFirmwareVersion) lstrcpynA(pFirmwareVersion,
                                    strstr(resp, "firmware") ? "openvci-ELM327" : "?", 80);
    if (pDllVersion) lstrcpynA(pDllVersion, "OpenVCI 0.1.0", 80);
    if (pApiVersion) lstrcpynA(pApiVersion, "04.04", 80);
    return STATUS_NOERROR;
}

__declspec(dllexport) long PassThruGetLastError(char *pErrorDescription)
{
    if (!pErrorDescription) return ERR_NULL_PARAMETER;
    lstrcpynA(pErrorDescription, g_last_error, 255);
    return STATUS_NOERROR;
}

__declspec(dllexport) long PassThruStartPeriodicMsg(unsigned long ChannelID,
                                                    PASSTHRU_MSG *pMsg,
                                                    unsigned long *pMsgID,
                                                    unsigned long TimeInterval)
{ return ERR_NOT_SUPPORTED; }

__declspec(dllexport) long PassThruStopPeriodicMsg(unsigned long ChannelID,
                                                  unsigned long MsgID)
{ return ERR_NOT_SUPPORTED; }

__declspec(dllexport) long PassThruSetProgrammingVoltage(
        unsigned long DeviceID, unsigned long PinNumber, unsigned long Voltage)
{ return ERR_NOT_SUPPORTED; }

/* ------------------------------------------------------------------ */

BOOL WINAPI DllMain(HINSTANCE hinst, DWORD reason, LPVOID reserved)
{
    switch (reason) {
    case DLL_PROCESS_ATTACH:
        InitializeCriticalSection(&g_lock);
        DisableThreadLibraryCalls(hinst);
        break;
    case DLL_PROCESS_DETACH:
        if (g_sock != INVALID_SOCKET) closesocket(g_sock);
        if (g_wsastarted) WSACleanup();
        DeleteCriticalSection(&g_lock);
        break;
    }
    return TRUE;
}
