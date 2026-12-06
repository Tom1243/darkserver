#include "ServerLanguage.h"
#include "GQuestLoseQuestItemElement.h"

#include "GCSystemMessage.h"
#include "GQuestInventory.h"
#include "Player.h"
#include "PlayerCreature.h"

GQuestElement::ResultType GQuestLoseQuestItemElement::checkCondition(PlayerCreature* pPC) const {
    GQuestInventory& inventory = pPC->getGQuestManager()->getGQuestInventory();

    list<ItemType_t>::iterator itr = find(inventory.getItems().begin(), inventory.getItems().end(), m_ItemType);
    if (itr == inventory.getItems().end())
        return FAIL;

    inventory.getItems().erase(itr);
    pPC->getPlayer()->sendPacket(inventory.getInventoryPacket());

    GCSystemMessage gcSM;
    gcSM.setMessage(ServerLanguage::text("GQuestLoseQuestItemElement.you_received_the_quest_item", "삿돤훨蛟돛야."));
    pPC->getPlayer()->sendPacket(&gcSM);

    return OK;
}

GQuestLoseQuestItemElement* GQuestLoseQuestItemElement::makeElement(XMLTree* pTree) {
    GQuestLoseQuestItemElement* pRet = new GQuestLoseQuestItemElement;

    DWORD itemType;
    if (pTree->GetAttribute("id", itemType))
        pRet->m_ItemType = itemType;

    return pRet;
}

GQuestLoseQuestItemElement g_LoseQuestItemElement;
