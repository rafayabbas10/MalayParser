import json
import re

def classify_sentence(sentence_text, metadata, definition_text=""):
    """
    Classify a sentence based on italic formatting in metadata.
    Uses positional matching to select the correct metadata entry.
    Returns: dict with classification and extracted parts for Sample Terms
    """
    if not sentence_text.strip():
        return {"classification": "Empty", "text": sentence_text}
    
    # Get words from the sentence (split by spaces)
    sentence_words = sentence_text.split()
    
    italic_count = 0
    regular_count = 0
    word_classifications = []  # Track each word's italic status
    used_metadata_indices = set()  # Track which metadata entries we've used
    
    # Find the position of this sentence in the full definition text
    sentence_start_pos = definition_text.find(sentence_text) if definition_text else -1
    
    # Check each word in sentence against metadata using positional matching
    for word_index, sentence_word in enumerate(sentence_words):
        # Clean the sentence word of punctuation for better matching
        clean_sentence_word = re.sub(r'[^\w~-]', '', sentence_word.lower())
        
        # Skip empty words after cleaning
        if not clean_sentence_word:
            word_classifications.append({'word': sentence_word, 'italic': False})
            continue
            
        # Find the best metadata match using positional strategy
        word_found = False
        matched_meta_word = ""
        is_italic = False
        best_meta_index = -1
        
        # Strategy 1: Find all possible matches first
        possible_matches = []
        
        for meta_index, meta_item in enumerate(metadata):
            meta_word = meta_item.get('word', '')
            
            # Exact match with original word (including punctuation)
            if sentence_word.lower() == meta_word.lower():
                possible_matches.append({
                    'meta_index': meta_index,
                    'meta_word': meta_word,
                    'italic': meta_item.get('italic', False),
                    'match_type': 'exact_with_punct'
                })
            else:
                # Exact match after cleaning punctuation
                clean_meta_word = re.sub(r'[^\w~-]', '', meta_word.lower())
                if clean_sentence_word == clean_meta_word:
                    possible_matches.append({
                        'meta_index': meta_index,
                        'meta_word': meta_word,
                        'italic': meta_item.get('italic', False),
                        'match_type': 'exact_clean'
                    })
                # Prefix match (sentence word matches start of metadata word)
                elif (len(clean_sentence_word) >= 2 and len(clean_meta_word) >= 2 and
                      clean_meta_word.startswith(clean_sentence_word) and 
                      clean_sentence_word != clean_meta_word):
                    possible_matches.append({
                        'meta_index': meta_index,
                        'meta_word': meta_word,
                        'italic': meta_item.get('italic', False),
                        'match_type': 'prefix'
                    })
                # Containment match (for longer words)
                elif (len(clean_sentence_word) >= 3 and len(clean_meta_word) >= 3 and
                      clean_sentence_word != clean_meta_word and
                      (clean_sentence_word in clean_meta_word or clean_meta_word in clean_sentence_word)):
                    possible_matches.append({
                        'meta_index': meta_index,
                        'meta_word': meta_word,
                        'italic': meta_item.get('italic', False),
                        'match_type': 'containment'
                    })
        
        # Strategy 2: Choose the best match based on position and quality
        if possible_matches:
            # If we found the sentence position, prefer matches near that position
            if sentence_start_pos >= 0:
                # Calculate expected metadata position for this word
                # Count words before this sentence in the definition
                text_before_sentence = definition_text[:sentence_start_pos]
                words_before = len(text_before_sentence.split())
                expected_meta_pos = words_before + word_index
                
                # Find the match using improved logic:
                # 1. Prioritize exact match type
                # 2. Prefer unused metadata entries
                # 3. Among unused entries, prefer those closer to expected position
                # 4. Among used entries, heavily penalize but still consider for edge cases
                max_used_index = max(used_metadata_indices) if used_metadata_indices else -1
                
                best_match = min(possible_matches, 
                               key=lambda m: (
                                   # Heavy penalty for already used metadata (this should be first priority)
                                   1000 if m['meta_index'] in used_metadata_indices else 0,
                                   # Then match type priority
                                   0 if m['match_type'] == 'exact_with_punct' else
                                   1 if m['match_type'] == 'exact_clean' else
                                   2 if m['match_type'] == 'prefix' else
                                   3 if m['match_type'] == 'containment' else 4,
                                   # Prefer entries that come after the last used index
                                   1 if m['meta_index'] <= max_used_index else 0,
                                   # Distance to expected position
                                   abs(m['meta_index'] - expected_meta_pos)
                               ))
                
            else:
                # Fallback: prefer exact and prefix matches
                priority_matches = [m for m in possible_matches if m['match_type'] in ['exact_with_punct', 'exact_clean', 'prefix']]
                best_match = priority_matches[0] if priority_matches else possible_matches[0]
            
            matched_meta_word = best_match['meta_word']
            is_italic = best_match['italic']
            best_meta_index = best_match['meta_index']
            word_found = True
            
            # Track that we've used this metadata entry
            used_metadata_indices.add(best_meta_index)
        
        if word_found:
            word_classifications.append({'word': sentence_word, 'italic': is_italic})
            if is_italic:
                italic_count += 1
            else:
                regular_count += 1
        else:
            # Word not found in metadata, assume regular
            word_classifications.append({'word': sentence_word, 'italic': False})
            regular_count += 1
    
    # Classification logic
    total_words = italic_count + regular_count
    
    if total_words == 0:
        return {"classification": "Unknown", "text": sentence_text}
    
    # If all words are italic
    if italic_count > 0 and regular_count == 0:
        return {"classification": "Sample Sentence", "text": sentence_text}
    # If no words are italic
    elif italic_count == 0 and regular_count > 0:
        return {"classification": "Main Definition", "text": sentence_text}
    # If mix of italic and regular - extract parts using NEW TILDE-BASED LOGIC
    else:
        # Check if sentence contains tilde - if not, treat as Main Definition
        if '~' not in sentence_text:
            return {"classification": "Main Definition", "text": sentence_text}
        
        # NEW LOGIC: Check for tilde presence and position
        sample_term_words = []
        sample_definition_words = []
        
        # Check if first word is "="
        if sentence_words and sentence_words[0].strip() == "=":
            sample_term_words.append(sentence_words[0])
        
        # Find tilde positions in the sentence (character-level)
        tilde_positions = [i for i, char in enumerate(sentence_text.lower()) if char == '~']
        
        # NEW: Find tilde-associated words using metadata adjacency
        tilde_associated_indices = set()
        
        # Find words that contain tildes in metadata
        tilde_word_indices = []
        for meta_index, meta_item in enumerate(metadata):
            meta_word = meta_item.get('word', '')
            if '~' in meta_word:
                tilde_word_indices.append(meta_index)
        
        # For each tilde word, expand in both directions until hitting regular words
        for tilde_meta_index in tilde_word_indices:
            # Add the tilde word itself
            tilde_associated_indices.add(tilde_meta_index)
            
            # Expand backwards
            for i in range(tilde_meta_index - 1, -1, -1):
                if i < len(metadata) and metadata[i].get('italic', False):
                    tilde_associated_indices.add(i)
                else:
                    break  # Stop at first regular word
            
            # Expand forwards
            for i in range(tilde_meta_index + 1, len(metadata)):
                if i < len(metadata) and metadata[i].get('italic', False):
                    tilde_associated_indices.add(i)
                else:
                    break  # Stop at first regular word
        
        # For each word, determine if it should go to sample term or definition
        for word_index, word_info in enumerate(word_classifications):
            word = word_info['word']
            is_italic = word_info['italic']
            
            # Skip "=" if it's already added as first word
            if word.strip() == "=" and word_index == 0:
                continue
            
            # Check if this word is associated with a tilde
            is_tilde_associated = False
            
            if is_italic:
                # Method 1: Character-level proximity check (existing logic)
                word_start = sentence_text.lower().find(word.lower())
                if word_start != -1:
                    word_end = word_start + len(word)
                    
                    # Check if word contains tilde or is adjacent to tilde
                    for tilde_pos in tilde_positions:
                        # Word contains tilde
                        if word_start <= tilde_pos <= word_end:
                            is_tilde_associated = True
                            break
                        # Word is immediately before or after tilde (within 2 characters)
                        elif abs(tilde_pos - word_start) <= 2 or abs(tilde_pos - word_end) <= 2:
                            is_tilde_associated = True
                            break
                
                # Method 2: Metadata adjacency check (new logic)
                if not is_tilde_associated:
                    # Find this word's metadata index (from used_metadata_indices tracking)
                    # We need to find which metadata entry corresponds to this word
                    # This is complex since we need to reverse-lookup the metadata index
                    # Let's use a simpler approach: check all tilde-associated metadata indices
                    
                    # Find all possible metadata matches for this word
                    possible_meta_indices = []
                    for meta_index, meta_item in enumerate(metadata):
                        meta_word = meta_item.get('word', '')
                        
                        # Check various matching criteria
                        clean_word = re.sub(r'[^\w~-]', '', word.lower())
                        clean_meta_word = re.sub(r'[^\w~-]', '', meta_word.lower())
                        
                        if (word.lower() == meta_word.lower() or 
                            clean_word == clean_meta_word or
                            (len(clean_word) >= 2 and len(clean_meta_word) >= 2 and
                             (clean_meta_word.startswith(clean_word) or clean_word in clean_meta_word))):
                            possible_meta_indices.append(meta_index)
                    
                    # Check if any of the possible metadata indices are tilde-associated
                    for meta_idx in possible_meta_indices:
                        if meta_idx in tilde_associated_indices:
                            is_tilde_associated = True
                            break
            
            # Assign to sample term or definition based on tilde association
            if is_italic and is_tilde_associated:
                sample_term_words.append(word)
            else:
                sample_definition_words.append(word)
        
        return {
            "classification": "Sample Term",
            "sample_term": ' '.join(sample_term_words).strip(),
            "sample_term_definition": ' '.join(sample_definition_words).strip(),
            "original_text": sentence_text
        }

def process_definition(definition_obj):
    """
    Process a single definition object and classify its sentences.
    """
    definition_text = definition_obj.get('definition', '')
    metadata = definition_obj.get('definition_metadata', [])
    sense = definition_obj.get('sense', '')
    
    # Split by semicolons and colons
    sentences = re.split(r'[;:]', definition_text)
    
    classified_sentences = []
    
    for sentence in sentences:
        sentence = sentence.strip()
        if sentence:  # Skip empty sentences
            classification_result = classify_sentence(sentence, metadata, definition_text)
            
            # Handle different classification types
            if classification_result['classification'] == 'Sample Term':
                # For Sample Terms, create two separate entries
                classified_sentences.append({
                    'text': classification_result['sample_term'],
                    'classification': 'Sample Term',
                    'original_text': classification_result['original_text']
                })
                classified_sentences.append({
                    'text': classification_result['sample_term_definition'],
                    'classification': 'Sample Term Definition',
                    'original_text': classification_result['original_text']
                })
            else:
                # For other classifications, use the existing structure
                classified_sentences.append({
                    'text': classification_result.get('text', sentence),
                    'classification': classification_result['classification']
                })
    
    return {
        'sense': sense,
        'original_definition': definition_text,
        'classified_sentences': classified_sentences,
        'metadata_count': len(metadata)
    }

# Load the JSON data
print("Loading JSON data...")
with open('OutputwithMetadata_Pages1709to2305_UltraFast/dictionary_entries_pages_1709to2305_ultra_fast.json', 'r', encoding='utf-8') as file:
    data = json.load(file)

print(f"Total entries found: {len(data)}")
print("=" * 80)

# Process each entry
processed_data = []

for i, entry in enumerate(data):
    # Print progress every 10 entries or for first/last entries
    if i % 10 == 0 or i == len(data) - 1:
        print(f"Processing entry {i + 1} of {len(data)} ({(i+1)/len(data)*100:.1f}%)")
    
    # Basic entry information
    term = entry.get('term', 'NO TERM')
    # Check both 'origin' and 'roman_numeral' fields for backward compatibility
    origin = entry.get('origin', entry.get('roman_numeral', 'NO CLASSIFICATION'))
    
    processed_entry = {
        'term': term,
        'origin': origin,
        'main_definitions': [],
        'sub_terms': []
    }
    
    # Process main definitions
    definitions = entry.get('definitions', [])
    
    for j, definition in enumerate(definitions):
        processed_def = process_definition(definition)
        processed_entry['main_definitions'].append(processed_def)
    
    # Process sub-terms
    sub_terms = entry.get('sub_terms', [])
    if sub_terms:
        for j, sub_term_obj in enumerate(sub_terms):
            sub_term_name = sub_term_obj.get('sub_term', 'NO SUB-TERM')
            sub_definitions = sub_term_obj.get('definitions', [])
            
            processed_sub_term = {
                'sub_term': sub_term_name,
                'definitions': []
            }
            
            for k, sub_definition in enumerate(sub_definitions):
                processed_sub_def = process_definition(sub_definition)
                processed_sub_term['definitions'].append(processed_sub_def)
            
            processed_entry['sub_terms'].append(processed_sub_term)
    
    processed_data.append(processed_entry)

# Save processed data
print("\nSaving processed data...")
with open('processed_definitions.json', 'w', encoding='utf-8') as file:
    json.dump(processed_data, file, ensure_ascii=False, indent=2)

print("Done! Processed data saved to 'processed_definitions.json'")

# Summary statistics
print("\n" + "=" * 80)
print("SUMMARY STATISTICS")
print("=" * 80)

total_sentences = 0
classification_counts = {
    'Main Definition': 0,
    'Sample Sentence': 0,
    'Sample Term': 0,
    'Sample Term Definition': 0,
    'Unknown': 0,
    'Empty': 0
}

for entry in processed_data:
    # Count main definitions
    for main_def in entry['main_definitions']:
        for sentence in main_def['classified_sentences']:
            total_sentences += 1
            classification = sentence['classification']
            classification_counts[classification] = classification_counts.get(classification, 0) + 1
    
    # Count sub-term definitions
    for sub_term in entry['sub_terms']:
        for sub_def in sub_term['definitions']:
            for sentence in sub_def['classified_sentences']:
                total_sentences += 1
                classification = sentence['classification']
                classification_counts[classification] = classification_counts.get(classification, 0) + 1

print(f"Total sentences processed: {total_sentences}")
for classification, count in classification_counts.items():
    percentage = (count / total_sentences * 100) if total_sentences > 0 else 0
    print(f"  {classification}: {count} ({percentage:.1f}%)")