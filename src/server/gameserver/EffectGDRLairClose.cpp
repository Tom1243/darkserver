#include "EffectGDRLairClose.h"

#include "GDRLairMessages.h"
#include "Properties.h"

#include "GCSystemMessage.h"
#include "GDRLairManager.h"
#include "ZoneGroupManager.h"

void EffectGDRLairClose::affect() {
    setNextTime(600);

    const GDRLairMessages messages = GDRLairMessages::load(g_pConfig->getProperty("HomePath"));
    GCSystemMessage gcSM;
    gcSM.setMessage(messages.countdown(m_MinutesCount));
    g_pZoneGroupManager->broadcast(&gcSM);
    m_MinutesCount--;
}

void EffectGDRLairClose::unaffect() {
    __BEGIN_TRY

    const GDRLairMessages messages = GDRLairMessages::load(g_pConfig->getProperty("HomePath"));
    cout << messages.console << endl;
    GDRLairManager::Instance().close();

    GCSystemMessage gcSM;
    gcSM.setMessage(messages.closed);
    g_pZoneGroupManager->broadcast(&gcSM);

    __END_CATCH
}
